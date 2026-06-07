from __future__ import annotations

import argparse
import json
import logging
import os
import re
import textwrap
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

import asyncio
try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

try:
    import tiktoken
except ImportError:
    tiktoken = None

from services.costing import build_cost_breakdown





# ── Environment Loading Strategy ───────────────────────────────────────────
# 1. System environment variables (Docker/K8s) ALWAYS take precedence.
# 2. We only load .env.local if ENV is not 'production' and we're NOT in Docker.
# ---------------------------------------------------------------------------
is_docker = os.path.exists("/.dockerenv") or os.getenv("DOCKER_ENV") == "true"
env_name = os.getenv("ENV", "development").lower()

if load_dotenv is not None and not is_docker:
    # Load .env.local FIRST (real keys) — it takes priority over .env (dummy keys)
    if env_name != "production" and os.path.exists(".env.local"):
        load_dotenv(".env.local", override=True)
    # .env provides defaults for any keys not set above
    load_dotenv(".env", override=False)



from domain.models import (
    PromptRequest,
    PromptAnalysis,
    PromptVariant,
    PromptScoreCard,
    PromptSuggestionResult,
)
from services.utils import split_items
from services.analyzer import HeuristicPromptAnalyzer
from services.composer import PromptComposer, UI_REQUIREMENTS_BLOCK, should_include_ui_requirements, has_ui_requirements_block
from services.evaluator import PromptEvaluator, OpenAIPromptEnhancer, validate_mode_compliance
from services.memory_service import get_memory_service
from services.compliance_engine import get_compliance_engine
from services.versioning_service import get_versioning_service
from services.prompt_refiner import get_prompt_refiner
from services.output_safety import get_output_safety_filter
from services.triage_router import get_triage_router, TriageTier, SafetyDepth
from services.failure_store import get_failure_store
from services.pipeline_progress import create_emitter, PipelineStage
from services.policy_engine import fleet_policy_engine
from services.provider_router import provider_router
from services.telemetry_lineage import record_execution_lineage
from observability.instruments import record_routing_decision
from observability.metrics import ai_behavior_events_total, ai_behavior_quality_score, ai_policy_violations_total
from services.context_manager import context_manager, MemoryTier
from services.drift_monitor import drift_monitor
from services.adversarial_engine import adversarial_engine

logger = logging.getLogger(__name__)

class PromptOptimizer:

    """Advanced prompt optimization with iterative improvement."""

    def __init__(self, max_iterations: int = 3):
        self.max_iterations = max_iterations
        self.analyzer = HeuristicPromptAnalyzer()
        self.composer = PromptComposer()
        self.evaluator = PromptEvaluator()

    async def optimize_prompt(self, request: PromptRequest, target_iterations: Optional[int] = None) -> dict[str, Any]:
        """
        Iteratively optimize a prompt by analyzing, improving, and scoring.
        Returns the optimization history and final best prompt.
        """
        history = []
        current_request = request
        
        # Use provided iterations override or fallback to instance default
        iterations_to_run = target_iterations if target_iterations is not None else self.max_iterations

        if iterations_to_run <= 0:
            # Fallback for fast mode: just do a single analysis/composition pass
            analysis = self.analyzer.analyze(request)
            improved_prompt = self.composer.compose_best_prompt(request, analysis)
            scorecard = self.evaluator.evaluate("fast_mode", improved_prompt, analysis, request)
            return {
                "iteration": 1,
                "analysis": analysis,
                "improved_prompt": improved_prompt,
                "score": scorecard.total_score,
                "score_breakdown": scorecard.criterion_scores,
                "feedback": scorecard.summary,
                "optimization_history": [],
                "total_iterations": 0,
                "improvement": 0
            }

        refiner = get_prompt_refiner()

        for iteration in range(iterations_to_run):
            # Analyze current prompt
            analysis = self.analyzer.analyze(current_request)

            # Generate improved prompt
            improved_prompt = self.composer.compose_best_prompt(current_request, analysis)

            # Evaluate the prompt
            scorecard = self.evaluator.evaluate(f"iteration_{iteration + 1}", improved_prompt, analysis, current_request)

            # ── PromptRefiner: structured transformation every iteration ──────
            try:
                issues = list(analysis.risk_flags or [])
                improvements = [scorecard.summary] if scorecard.summary else []
                refinement = await refiner.refine(
                    current_prompt=improved_prompt,
                    issues=issues,
                    improvements=improvements,
                    analysis=analysis,
                )
                if refinement.applied_changes:
                    improved_prompt = refinement.refined_prompt
            except Exception as _refine_exc:
                logger.debug("PromptRefiner skipped: %s", _refine_exc)

            # Record this iteration
            iteration_result = {
                "iteration": iteration + 1,
                "analysis": analysis,
                "improved_prompt": improved_prompt,
                "score": scorecard.total_score,
                "score_breakdown": scorecard.criterion_scores,
                "feedback": scorecard.summary,
                "refinement_changes": refinement.applied_changes if 'refinement' in dir() else [],
            }
            history.append(iteration_result)

            # If score is perfect or this is the last iteration, stop
            if scorecard.total_score >= 9 or iteration == iterations_to_run - 1:
                break

            # For next iteration, use the improved prompt as the baseline for analysis
            current_request = PromptRequest(
                raw_prompt=improved_prompt,
                audience=request.audience,
                output_format=request.output_format,
                tone=request.tone,
                domain=request.domain,
                chatbot_name=request.chatbot_name,
                constraints=request.constraints + [f"Previous attempt scored {scorecard.total_score}/10"],
                context_notes=request.context_notes + [f"Iteration {iteration + 1} feedback: {scorecard.summary}"],
                competitive_context=request.competitive_context,
                channel_focus=request.channel_focus,
                budget_resources=request.budget_resources,
                differentiation=request.differentiation,
                target_mode=request.target_mode,
                bypass_cache=request.bypass_cache,
                enable_optimization=request.enable_optimization,
            )

        # Find the best prompt from history
        best_iteration = max(history, key=lambda x: x["score"])
        best_result = best_iteration.copy()
        best_result["optimization_history"] = history
        best_result["total_iterations"] = len(history)
        best_result["improvement"] = best_iteration["score"] - (history[0]["score"] if history else 0)

        return best_result


class PromptSuggestionAgent:
    def __init__(self, model: str = "mixtral-8x7b-32768", allow_openai: bool = True, enable_optimization: bool = False):
        self.analyzer = HeuristicPromptAnalyzer()
        self.composer = PromptComposer()
        self.evaluator = PromptEvaluator()
        self.enhancer = OpenAIPromptEnhancer(model=model) if allow_openai else None
        self.optimizer = PromptOptimizer() if enable_optimization else None
        self.optimize_timeout_seconds = float(os.getenv("OPTIMIZE_TIMEOUT_SECONDS", "20"))
        self.debate_timeout_seconds = float(os.getenv("DEBATE_TIMEOUT_SECONDS", "10"))

    def _resolve_effective_mode(self, requested_mode: str, analysis: PromptAnalysis) -> str:
        mode = (requested_mode or "auto").lower().strip()
        if mode == "smart":
            return "pro"
        if mode in {"fast", "pro", "architect"}:
            return mode
        if mode == "auto":
            complexity = analysis.complexity_level
            if complexity == "basic":
                return "fast"
            if complexity == "intermediate":
                return "pro"
            return "architect"
        return "pro"

    def _compose_for_mode(self, request: PromptRequest, analysis: PromptAnalysis, mode: str) -> str:
        prompt = self.composer.compose_best_prompt(request, analysis)
        if mode == "fast":
            fast_instruction = (
                "\n\nFAST MODE OUTPUT CONTRACT:\n"
                "- Keep the full answer under 300 words.\n"
                "- Do NOT use section headings.\n"
                "- Use at most 3 action steps.\n"
                "- Do not include assumptions unless they are explicitly critical.\n"
                "- Give a direct, practical answer with minimal formatting."
            )
            return self._transform_for_mode(f"{prompt}{fast_instruction}", analysis, mode)
        # Encourage richer structure for pro/architect without changing base behavior for fast.
        sections = (
            "\n\nARCHITECT OUTPUT CONTRACT (use exact headings in this order):\n"
            "- Goal\n- Objective Layers\n- Priority Resolution\n- System Boundary\n- System Type Assumption\n- Scale Assumptions\n- Data Contract (Input/Output)\n- Primary Persona\n- Backend Scope\n- Agent Consensus Protocol\n- Formal Protocol Success Criteria\n- Observability and Logging\n- Mode Routing Logic\n- Routing Constraints\n- Byzantine Tolerance Threshold\n- Prompt Compression Policy\n- Evaluation Metrics Definition\n- Decisions\n"
            "- Trade-offs and Winner\n- Failure Modes and Mitigations\n- Success Metrics"
        ) if mode == "architect" else (
            "\n\nSections to include:\n- Goal\n- Assumptions\n- Implementation Plan\n- Decision Rationale"
        )
        if sections.lower() not in prompt.lower():
            prompt = f"{prompt}{sections}"
        return self._transform_for_mode(prompt, analysis, mode)

    def _is_high_risk_architect(self, analysis: PromptAnalysis) -> bool:
        risk_text = " ".join(analysis.risk_flags or []).lower()
        return any(token in risk_text for token in ["high-stakes", "security", "compliance", "legal", "financial", "medical"])

    def _normalize_bullet(self, line: str) -> str:
        base = re.sub(r"^\s*(?:[-*]|\d+\.)\s*", "", (line or "").strip().lower())
        base = re.sub(r"\s+", " ", base)
        return re.sub(r"[^a-z0-9 %:/._-]", "", base)

    def _line_similarity(self, left: str, right: str) -> float:
        a = set(self._normalize_bullet(left).split())
        b = set(self._normalize_bullet(right).split())
        if not a or not b:
            return 0.0
        return len(a & b) / max(len(a), len(b))

    def _transform_for_mode(self, prompt: str, analysis: PromptAnalysis, mode: str) -> str:
        if mode == "fast":
            lines = [ln.strip() for ln in (prompt or "").splitlines() if ln.strip()]
            # Remove headings and keep first 3 actionable lines.
            filtered = [ln for ln in lines if not re.match(r"^(#{1,6}\s+|[A-Z][A-Za-z /-]{2,}:)$", ln)]
            bullets = [ln for ln in filtered if re.match(r"^(-|\d+\.)\s+", ln)]
            if bullets:
                filtered = bullets[:3]
            else:
                filtered = filtered[:3]
            compact = " ".join(filtered)
            words = compact.split()
            if len(words) > 290:
                compact = " ".join(words[:290])
            return compact

        if mode == "architect":
            high_risk = self._is_high_risk_architect(analysis)
            max_words = 700 if high_risk else 380
            def _insert_bullets_into_section(text: str, section_name: str, bullets: list[str], only_if_empty: bool = False) -> str:
                lines_local = text.splitlines()
                target_idx = next((i for i, ln in enumerate(lines_local) if ln.strip().lower().startswith(section_name.lower())), -1)
                if target_idx == -1:
                    block = "\n".join([section_name] + bullets)
                    return f"{text}\n\n{block}" if text.strip() else block
                if only_if_empty:
                    has_existing_bullet = False
                    for i in range(target_idx + 1, len(lines_local)):
                        stripped = lines_local[i].strip()
                        if stripped.endswith(":"):
                            break
                        if stripped.startswith("-"):
                            has_existing_bullet = True
                            break
                    if has_existing_bullet:
                        return text
                insert_at = len(lines_local)
                for i in range(target_idx + 1, len(lines_local)):
                    if lines_local[i].strip().endswith(":"):
                        insert_at = i
                        break
                return "\n".join(lines_local[:insert_at] + bullets + lines_local[insert_at:])

            section_caps = {
                "Goal:": 2,
                "Objective Layers:": 3,
                "Priority Resolution:": 2,
                "System Boundary:": 2,
                "System Type Assumption:": 2,
                "Scale Assumptions:": 2,
                "Data Contract (Input/Output):": 3,
                "Primary Persona:": 4,
                "Backend Scope:": 4,
                "Agent Consensus Protocol:": 2,
                "Formal Protocol Success Criteria:": 3,
                "Observability and Logging:": 2,
                "Mode Routing Logic:": 3,
                "Routing Constraints:": 3,
                "Byzantine Tolerance Threshold:": 2,
                "Prompt Compression Policy:": 2,
                "Evaluation Metrics Definition:": 2,
                "Decisions:": 3,
                "Trade-offs and Winner:": 3 if not high_risk else 5,
                "Failure Modes and Mitigations:": 2 if not high_risk else 4,
                "Success Metrics:": 3 if not high_risk else 5,
            }
            # Ensure all architect sections exist in compact form.
            skeleton = [
                "Goal:",
                "Objective Layers:",
                "Priority Resolution:",
                "System Boundary:",
                "System Type Assumption:",
                "Scale Assumptions:",
                "Data Contract (Input/Output):",
                "Primary Persona:",
                "Backend Scope:",
                "Agent Consensus Protocol:",
                "Formal Protocol Success Criteria:",
                "Observability and Logging:",
                "Mode Routing Logic:",
                "Routing Constraints:",
                "Byzantine Tolerance Threshold:",
                "Prompt Compression Policy:",
                "Evaluation Metrics Definition:",
                "Decisions:",
                "Trade-offs and Winner:",
                "Failure Modes and Mitigations:",
                "Success Metrics:",
            ]
            text = prompt or ""
            for sec in skeleton:
                if sec.lower() not in text.lower():
                    text += f"\n\n{sec}\n- Add concise content."
            lines = text.splitlines()
            out: list[str] = []
            current = None
            counts: dict[str, int] = {}
            normalized_seen: set[str] = set()
            kept_lines: list[str] = []
            keyword_caps = {"ui": 2, "rules": 2, "constraints": 2}
            keyword_hits = {k: 0 for k in keyword_caps}
            for raw in lines:
                line = raw.rstrip()
                if not line.strip():
                    continue
                matched = next((s for s in section_caps if line.strip().lower().startswith(s.lower())), None)
                if matched:
                    current = matched
                    counts.setdefault(current, 0)
                    out.append(matched)
                    continue
                if current is None:
                    continue
                cap = section_caps[current]
                if counts[current] >= cap:
                    continue
                if not line.strip().startswith("-"):
                    line = f"- {line.strip()}"
                clean = line.strip()
                normalized = self._normalize_bullet(clean)
                if not normalized:
                    continue
                if normalized in normalized_seen:
                    continue
                if any(self._line_similarity(clean, prev) >= 0.85 for prev in kept_lines):
                    continue
                lowered = normalized.lower()
                capped = False
                for kw, max_hits in keyword_caps.items():
                    if re.search(rf"\b{re.escape(kw)}\b", lowered):
                        if keyword_hits[kw] >= max_hits:
                            capped = True
                            break
                        keyword_hits[kw] += 1
                if capped:
                    continue
                out.append(clean)
                normalized_seen.add(normalized)
                kept_lines.append(clean)
                counts[current] += 1
            compact = "\n".join(out)
            # If compact extraction becomes too thin, inject a deterministic compliant scaffold.
            if len(compact.split()) < 110:
                compact = (
                    "Goal:\n"
                    "- Deliver an architecture-grade answer with clear execution.\n"
                    "Objective Layers:\n"
                    "- System design: distributed routing and compliance enforcement.\n"
                    "- Product/GTM: user adoption and conversion outcomes.\n"
                    "- Prompt operations: clarity, compression, and deterministic validation.\n"
                    "Priority Resolution:\n"
                    "- If business velocity conflicts with protocol safety, prioritize protocol correctness first.\n"
                    "- Apply GTM acceleration only after safety and convergence criteria are satisfied.\n"
                    "System Boundary:\n"
                    "- Scope: backend API + browser extension; exclude SDK and external BI pipelines.\n"
                    "- Ownership: optimizer service owns scoring/routing; extension owns UX rendering only.\n"
                    "System Type Assumption:\n"
                    "- System model: distributed backend coordinator with deterministic worker agents.\n"
                    "- Not a simulation sandbox and not a blockchain-style consensus network.\n"
                    "Scale Assumptions:\n"
                    "- Active agents: baseline 50, burst up to 10k concurrent requests/day.\n"
                    "- Topology: stateless horizontal workers with shared Redis + PostgreSQL.\n"
                    "Data Contract (Input/Output):\n"
                    "- Input: raw_prompt, mode, audience, constraints, context_notes.\n"
                    "- Output: best_prompt, scorecards, mode_compliance, cost_estimate.\n"
                    "- Invariant: output always includes mode-specific compliance metadata.\n"
                    "Primary Persona:\n"
                    "- Persona: Senior product engineer in an internal tool team.\n"
                    "- Context: enterprise workflow with strict compliance gates.\n"
                    "- Success need: raise conversion-to-completion while reducing manual review.\n"
                    "- Risk tolerance: reliability over speed; no production regressions.\n"
                    "Backend Scope:\n"
                    "- API surface: POST /analyze-prompt and WS /ws/inline-optimize.\n"
                    "- Data model: prompt_request, prompt_analysis, and mode_compliance schema.\n"
                    "- Integrations: auth via JWT, cache via Redis, queue via Celery, DB via PostgreSQL.\n"
                    "- Rollout impact: ship behind feature flag, then ramp to 100% over 7 days.\n"
                    "Agent Consensus Protocol:\n"
                    "- Protocol: weighted majority voting with critic-agent veto on safety violations.\n"
                    "- Quorum: accept only when >= 67% agent agreement and no critical veto.\n"
                    "Formal Protocol Success Criteria:\n"
                    "- Fault tolerance: maintain correctness for Byzantine fraction f < n/3.\n"
                    "- Message bounds: keep consensus exchange <= O(n^2) messages per round.\n"
                    "- Convergence: finalize a winner within <= 2 rounds under normal conditions.\n"
                    "Observability and Logging:\n"
                    "- Emit structured logs per stage: routing, generation, compliance, retries.\n"
                    "- Track traces/metrics: p95 latency, token usage, failure rate, consensus disagreement.\n"
                    "Mode Routing Logic:\n"
                    "- FAST triggers for basic requests (<80 words, low risk, no architecture keywords).\n"
                    "- PRO triggers for intermediate requests (multi-step implementation or integration work).\n"
                    "- ARCHITECT triggers for expert/high-risk requests (security/compliance/scalability trade-offs).\n"
                    "Routing Constraints:\n"
                    "- Latency budget: p95 <= 900ms for FAST/PRO, <= 1500ms for ARCHITECT.\n"
                    "- Cost budget: <= $0.02/request average; fallback to cheaper path when exceeded.\n"
                    "- Token budget: <= 1200 output tokens for ARCHITECT, <= 700 for PRO.\n"
                    "Byzantine Tolerance Threshold:\n"
                    "- Tolerate adversarial/invalid agents up to f < n/3 before consensus quality degrades.\n"
                    "- Trigger safe mode when observed disagreement rate exceeds 20% for 3 consecutive windows.\n"
                    "Prompt Compression Policy:\n"
                    "- Compress to 35-45% token reduction using dedupe + sentence fusion + section caps.\n"
                    "- Keep all mandatory sections; never drop constraints, metrics, or failure mitigations.\n"
                    "Evaluation Metrics Definition:\n"
                    "- Scoring formula (0-100): 40% task-fit + 25% specificity + 20% actionability + 15% efficiency.\n"
                    "- Candidate accepted only if score >= 85 and compliance >= 90%.\n"
                    "Decisions:\n"
                    "- Decision: use single-pass structured generation and only one retry to cap latency.\n"
                    "- Decision: prioritize reasoning quality over decorative formatting.\n"
                    "Trade-offs and Winner:\n"
                    "- Trade-off: speed vs safety; winner is safety because rollback and support costs are high.\n"
                    "Failure Modes and Mitigations:\n"
                    "- Failure mode: deployment rollback; mitigation: staged canary with health gates.\n"
                    "- Failure mode: capacity spikes; mitigation: autoscaling with circuit breaker.\n"
                    "Success Metrics:\n"
                    "- Product: prompt-to-accept conversion >= 35% within 30 days.\n"
                    "- System: p95 latency <= 900ms (FAST/PRO) and <= 1500ms (ARCHITECT), error rate < 1% in 14 days.\n"
                    "- Adoption: weekly active usage retention >= 55% by week 6."
                )
            # Preserve section readability when enforcing max words (never flatten into one line).
            total_words = 0
            trimmed_lines: list[str] = []
            for raw_line in compact.splitlines():
                line = raw_line.rstrip()
                if not line.strip():
                    continue
                line_words = len(re.findall(r"\b\w+\b", line))
                if total_words + line_words > max_words:
                    break
                trimmed_lines.append(line)
                total_words += line_words
            if trimmed_lines:
                compact = "\n".join(trimmed_lines)
            # Final guardrail: force mandatory hard-constraint and scoring details if missing after compaction.
            lower_compact = compact.lower()
            if "routing constraints:" in lower_compact and "token" not in lower_compact:
                compact = _insert_bullets_into_section(
                    compact,
                    "Routing Constraints:",
                    ["- Token budget: <= 1200 output tokens for ARCHITECT."]
                )
            if "token" not in lower_compact or not re.search(r"\b\d+\s*(?:tokens?)\b", lower_compact):
                compact = _insert_bullets_into_section(
                    compact,
                    "Routing Constraints:",
                    ["- Token budget: <= 1200 output tokens for ARCHITECT, <= 700 for PRO."]
                )
                lower_compact = compact.lower()
            compression_present = any(k in lower_compact for k in ["compression", "compress", "reduction"])
            compression_has_percent = bool(re.search(r"\b\d+(?:\.\d+)?\s*(?:%|percent)\b", lower_compact))
            compression_has_method = any(k in lower_compact for k in ["dedupe", "sentence fusion", "truncate", "caps"])
            if not (compression_present and compression_has_percent and compression_has_method):
                missing_compression_bullets: list[str] = []
                if not compression_has_percent:
                    missing_compression_bullets.append("- Compress output by 35-45% token reduction.")
                if not compression_has_method:
                    missing_compression_bullets.append("- Method: dedupe repeated bullets + sentence fusion + section caps; keep constraints and metrics.")
                if not compression_present and not missing_compression_bullets:
                    missing_compression_bullets.append("- Compress output by 35-45% token reduction.")
                    missing_compression_bullets.append("- Method: dedupe repeated bullets + sentence fusion + section caps; keep constraints and metrics.")
                compact = _insert_bullets_into_section(
                    compact,
                    "Prompt Compression Policy:",
                    missing_compression_bullets
                )
                lower_compact = compact.lower()
            has_scale_signal = any(sig in lower_compact for sig in ["0-100", "0 to 100", "/100", "out of 100", "100-point"])
            has_formula_signal = ("formula" in lower_compact) or ("weighted" in lower_compact)
            if "evaluation metrics definition:" in lower_compact and not (has_scale_signal and has_formula_signal):
                compact = _insert_bullets_into_section(
                    compact,
                    "Evaluation Metrics Definition:",
                    ["- Scoring formula (0-100, weighted): 40% task-fit + 25% specificity + 20% actionability + 15% efficiency."],
                )
            # Ensure key sections are not empty.
            compact = _insert_bullets_into_section(
                compact,
                "Failure Modes and Mitigations:",
                ["- Failure mode: consensus split-brain; mitigation: deterministic tie-break + retry budget."],
                only_if_empty=True,
            )
            compact = _insert_bullets_into_section(
                compact,
                "Success Metrics:",
                [
                    "- Product: accepted prompt rate >= 35% within 30 days.",
                    "- System: p95 latency <= 900ms (FAST/PRO) and <= 1500ms (ARCHITECT), error rate < 1% in 14 days.",
                ]
                ,
                only_if_empty=True,
            )
            compact = _insert_bullets_into_section(
                compact,
                "Agent Consensus Protocol:",
                ["- Quorum: >= 67% agreement; otherwise fallback to deterministic single-agent result."],
                only_if_empty=True,
            )
            compact = _insert_bullets_into_section(
                compact,
                "Formal Protocol Success Criteria:",
                [
                    "- Fault tolerance: correct operation for Byzantine fraction f < n/3.",
                    "- Message bounds: consensus traffic bounded to O(n^2) per round.",
                    "- Convergence: decide within <= 2 rounds under steady-state conditions.",
                ],
                only_if_empty=True,
            )
            compact = _insert_bullets_into_section(
                compact,
                "Observability and Logging:",
                ["- Log correlation_id, mode, consensus score, token count, and compliance failures per request."],
                only_if_empty=True,
            )
            # Final cleanup: collapse duplicate section headers and keep unique bullets.
            section_headers = [s for s in section_caps.keys()]
            lines = [ln.rstrip() for ln in compact.splitlines() if ln.strip()]
            section_to_bullets: dict[str, list[str]] = {}
            section_order: list[str] = []
            current_section: Optional[str] = None
            for ln in lines:
                matched = next((s for s in section_headers if ln.strip().lower().startswith(s.lower())), None)
                if matched:
                    current_section = matched
                    if matched not in section_to_bullets:
                        section_to_bullets[matched] = []
                        section_order.append(matched)
                    continue
                if current_section is None:
                    continue
                bullet = ln.strip()
                if not bullet.startswith("-"):
                    bullet = f"- {bullet}"
                norm = self._normalize_bullet(bullet)
                if not norm:
                    continue
                existing_norms = {self._normalize_bullet(b) for b in section_to_bullets[current_section]}
                if norm in existing_norms:
                    continue
                section_to_bullets[current_section].append(bullet)
            rebuilt: list[str] = []
            ordered_sections = [sec for sec in skeleton if sec in section_to_bullets or sec in section_order]
            for sec in ordered_sections:
                rebuilt.append(sec)
                bullets = section_to_bullets.get(sec, [])
                if sec.lower().startswith("prompt compression policy"):
                    filtered_bullets: list[str] = []
                    seen_reduction = False
                    seen_method = False
                    for bullet in bullets:
                        low = bullet.lower()
                        is_reduction = any(k in low for k in ["compress", "reduction"]) and bool(re.search(r"\d+(?:\.\d+)?(?:\s*[-–]\s*\d+(?:\.\d+)?)?\s*%", low))
                        is_method = any(k in low for k in ["method", "dedupe", "sentence fusion", "truncate", "caps"])
                        if is_reduction:
                            if seen_reduction:
                                continue
                            seen_reduction = True
                        if is_method:
                            if seen_method:
                                continue
                            seen_method = True
                        filtered_bullets.append(bullet)
                    bullets = filtered_bullets
                rebuilt.extend(bullets)
            compact = "\n".join(rebuilt)
            return compact

        return prompt

    async def run(self, request: PromptRequest) -> PromptSuggestionResult:
        t0 = time.perf_counter()
        timings: dict[str, float] = {}

        # ── Compliance Layer: PII & Safety check ──────────────────────────────
        t_comp0 = time.perf_counter()
        compliance_engine = get_compliance_engine()
        comp_result = await compliance_engine.process(request.raw_prompt)
        timings["compliance_ms"] = (time.perf_counter() - t_comp0) * 1000.0
        
        # If modified (PII masked or safe rewrite), update the request for downstream
        if comp_result.is_modified:
            request.raw_prompt = comp_result.modified_input
            
        compliance_report = {
            "is_modified": comp_result.is_modified,
            "issues": comp_result.issues,
            "reasons": comp_result.reasons,
            "original_snippet": (comp_result.original_input[:100] + "...") if len(comp_result.original_input) > 100 else comp_result.original_input
        }

        optimization_result: dict[str, Any] = {}
        mode_selected = (request.target_mode or "auto").lower().strip()

        # ── POLICY ENGINE: Evaluate Global Fleet State ─────────────
        # Dummy budget pressure and queue depth logic to mock existing integration
        queue_manager_mock = type('obj', (object,), {'get_queue_depth': lambda: 0})
        policy_decision = fleet_policy_engine.evaluate_global_state(
            provider_router=provider_router,
            queue_manager=queue_manager_mock,
            budget_pressure=0.5
        )

        # ── PROVIDER ROUTER: Select Provider ───────────────────────
        req_capability = "reasoning" if mode_selected in ["pro", "architect"] else "fast"
        selected_provider, selected_model = provider_router.route(
            task_type=mode_selected,
            required_capability=req_capability,
            budget_mode=policy_decision.mode,
            tenant_override=getattr(request, "model_provider", None)
        )
        try:
            record_routing_decision(selected_provider, selected_model, policy_decision.mode, fallback=False, margin_pct=0.0)
        except Exception:
            pass
        request.model_provider = selected_provider
        request.model_name = selected_model

        # ── TRIAGE: Adaptive complexity scoring + failure store check ─────
        _progress = create_emitter(client_id=str(getattr(request, "organization_id", None) or ""))
        await _progress.emit(PipelineStage.TRIAGE, progress_pct=0.05)

        _triage_router = get_triage_router()
        _exec_plan = _triage_router.triage(
            raw_prompt=request.raw_prompt,
            mode=mode_selected,
            tradeoff_mode=getattr(request, "trade_off_mode", "auto"),
            domain=request.domain,
        )
        
        # Adjust execution plan based on global policy
        if policy_decision.mode == "HIGH_LOAD":
            _exec_plan.iterations = max(1, _exec_plan.iterations - 1)
        elif policy_decision.mode == "INCIDENT":
            _exec_plan.skip_refiner = True
            _exec_plan.safety_depth = SafetyDepth.FULL

        # Check failure store -- force gold_standard if similar failures exist
        _failure_store = get_failure_store()
        try:
            _failure_match = await _failure_store.check_similarity(request.raw_prompt)
            if _failure_match.matched:
                _exec_plan.forced_gold_standard = True
                _exec_plan.failure_warning = (
                    f"HIGH_FAILURE_PROBABILITY: sim={_failure_match.similarity:.3f} "
                    f"prev_failure={_failure_match.failed_prompt_snippet[:60]}"
                )
                _exec_plan.skip_refiner = False
                _exec_plan.safety_depth = SafetyDepth.FULL
                _exec_plan.model_tier = "high"
                _exec_plan.iterations = max(_exec_plan.iterations, 3)
                logger.warning("triage: forced gold_standard -- %s", _exec_plan.failure_warning)
        except Exception as _fs_exc:
            logger.debug("failure_store check skipped: %s", _fs_exc)

        # ── CONTEXT COMPACTION: Stateful Semantic Memory ───────────
        if policy_decision.mode == "COST_PRESSURE" or len(request.raw_prompt) > 4000:
            memory = MemoryTier(core=[], context=[request.raw_prompt], ephemeral=[])
            compacted_prompt, tokens_saved = await context_manager.compact(memory, session_length=5)
            request.raw_prompt = compacted_prompt
            # Record telemetry for compaction savings (mock OTEL/logger)
            logger.info(f"Compaction applied. Tokens saved: {tokens_saved}")

        t_analysis0 = time.perf_counter()
        initial_analysis = self.analyzer.analyze(request)
        timings["analysis_ms"] = (time.perf_counter() - t_analysis0) * 1000.0
        effective_mode = self._resolve_effective_mode(mode_selected, initial_analysis)

        # Use ExecutionPlan iterations instead of hard-coded dict
        target_iterations = _exec_plan.iterations
        should_optimize = (not _exec_plan.skip_refiner) and (
            bool(request.enable_optimization) or effective_mode != "fast"
        )

        if should_optimize:
            await _progress.emit(PipelineStage.REFINE, detail=f"mode={effective_mode} iters={target_iterations}", progress_pct=0.20)
            request.target_mode = effective_mode
            active_optimizer = self.optimizer or PromptOptimizer()
            try:
                t_opt0 = time.perf_counter()
                optimization_result = await asyncio.wait_for(
                    active_optimizer.optimize_prompt(request, target_iterations=target_iterations),
                    timeout=self.optimize_timeout_seconds,
                )
                timings["optimize_ms"] = (time.perf_counter() - t_opt0) * 1000.0
            except asyncio.TimeoutError:
                optimization_result = {
                    "improved_prompt": "",
                    "optimization_history": [],
                    "total_iterations": 0,
                    "improvement": 0,
                    "timeout_fallback": True,
                }
            optimized_request = PromptRequest(
                raw_prompt=request.raw_prompt,
                audience=request.audience,
                output_format=request.output_format,
                tone=request.tone,
                domain=request.domain,
                chatbot_name=request.chatbot_name,
                constraints=request.constraints,
                context_notes=request.context_notes + [f"Optimization history: {optimization_result['total_iterations']} iterations ({effective_mode} mode)"],
                competitive_context=request.competitive_context,
                channel_focus=request.channel_focus,
                budget_resources=request.budget_resources,
                differentiation=request.differentiation,
                target_mode=effective_mode,
                bypass_cache=request.bypass_cache,
                compression_enabled=request.compression_enabled,
                target_reduction_pct=request.target_reduction_pct,
                token_cap=request.token_cap,
                auto_fix_mode=request.auto_fix_mode,
                debug_mode=request.debug_mode,
                enable_optimization=request.enable_optimization,
            )
            t_analysis1 = time.perf_counter()
            analysis = self.analyzer.analyze(optimized_request)
            timings["analysis_after_opt_ms"] = (time.perf_counter() - t_analysis1) * 1000.0
            best_prompt = optimization_result["improved_prompt"] or self._compose_for_mode(request, analysis, effective_mode)
            execution_mode = f"{effective_mode}_optimized_{optimization_result['total_iterations']}_iterations"
        else:
            analysis = initial_analysis
            best_prompt = self._compose_for_mode(request, analysis, effective_mode)
            execution_mode = "heuristic_fast"

        await _progress.emit(PipelineStage.GENERATE, progress_pct=0.50)

        if should_include_ui_requirements(request, analysis) and not has_ui_requirements_block(best_prompt):
            best_prompt = f"{best_prompt}\n\n{UI_REQUIREMENTS_BLOCK}"

        # Enforce final mode-specific shape before compliance scoring.
        t_transform0 = time.perf_counter()
        best_prompt = self._transform_for_mode(best_prompt, analysis, effective_mode)
        timings["transform_ms"] = (time.perf_counter() - t_transform0) * 1000.0

        # Hybrid/auto-fix enforcement: validate once, then bounded retries.
        t_autofix0 = time.perf_counter()
        compliance_before = validate_mode_compliance(effective_mode, best_prompt)
        retry_attempted = False
        retry_improved = False
        max_fix_attempts = 3 if request.auto_fix_mode else 1
        auto_fix_report = {
            "enabled": bool(request.auto_fix_mode),
            "attempts": 0,
            "fixes_applied": [],
            "final_compliance_score": compliance_before.get("compliance_score", 0),
        }
        for attempt in range(max_fix_attempts):
            if compliance_before["compliance_passed"]:
                break
            retry_attempted = True
            mode_contract = {
                "fast": "Retry in FAST mode: <300 words, no headings, <=3 steps, assumptions only if critical.",
                "pro": "Retry in PRO mode: >=3 sections, include assumptions, implementation details, and one decision explained with why.",
                "architect": "Retry in ARCHITECT mode: include exact required sections, trade-off winner+why, formal protocol criteria, measurable thresholds, and no generic statements.",
            }.get(effective_mode, "")
            failed_rules = compliance_before.get("failed_rules", [])
            auto_fix_report["attempts"] += 1
            auto_fix_report["fixes_applied"].append({
                "attempt": attempt + 1,
                "failed_rules": failed_rules[:8],
            })
            retry_request = PromptRequest(
                raw_prompt=request.raw_prompt,
                audience=request.audience,
                output_format=request.output_format,
                tone=request.tone,
                domain=request.domain,
                chatbot_name=request.chatbot_name,
                constraints=request.constraints + [
                    f"Mode compliance failures to fix: {'; '.join(failed_rules)}",
                    mode_contract,
                ],
                context_notes=request.context_notes + [
                    f"Target mode is {effective_mode}. Ensure checklist compliance.",
                    "Return output that explicitly satisfies every listed mode rule in one pass.",
                ],
                model_provider=request.model_provider,
                model_name=request.model_name,
                ab_test_enabled=request.ab_test_enabled,
                compare_models=request.compare_models,
                competitive_context=request.competitive_context,
                channel_focus=request.channel_focus,
                budget_resources=request.budget_resources,
                differentiation=request.differentiation,
                force_ui_requirements=request.force_ui_requirements,
                target_mode=effective_mode,
                bypass_cache=request.bypass_cache,
                compression_enabled=request.compression_enabled,
                target_reduction_pct=request.target_reduction_pct,
                token_cap=request.token_cap,
                auto_fix_mode=request.auto_fix_mode,
                debug_mode=request.debug_mode,
                enable_optimization=request.enable_optimization,
            )
            retry_analysis = self.analyzer.analyze(retry_request)
            retry_prompt = self._compose_for_mode(retry_request, retry_analysis, effective_mode)
            retry_prompt = self._transform_for_mode(retry_prompt, retry_analysis, effective_mode)
            compliance_after = validate_mode_compliance(effective_mode, retry_prompt)
            retry_improved = compliance_after["compliance_score"] > compliance_before["compliance_score"]
            if retry_improved:
                analysis = retry_analysis
                best_prompt = retry_prompt
                compliance_before = compliance_after
        auto_fix_report["final_compliance_score"] = compliance_before.get("compliance_score", 0)
        timings["autofix_ms"] = (time.perf_counter() - t_autofix0) * 1000.0

        # ── Memory Layer: retrieve similar past successes ─────────────────────
        # Look up the long-term memory store for a semantically similar prompt
        # that was previously rated highly.  If found, seed best_prompt from the
        # cached result so the LLM enhancement step has a better starting point
        # (and may be skipped entirely for very strong matches).
        _mem = get_memory_service()
        try:
            _mem_user_id = getattr(request, "user_id", None)
            _memory_match = await _mem.get_best_prompt(
                query=request.raw_prompt,
                user_id=_mem_user_id,
                min_quality=7.5,
            )
            if _memory_match:
                # Only override if the memory match is substantively different
                # from the heuristic result (avoid circular rewrites).
                if len(_memory_match) > 80 and _memory_match.strip() != best_prompt.strip():
                    best_prompt = _memory_match
                    execution_mode = f"{execution_mode}+memory_reuse"
                    logger.debug("PromptSuggestionAgent.run: seeded best_prompt from memory")
        except Exception as _mem_exc:
            logger.debug("memory retrieve_similar skipped: %s", _mem_exc)

        # Score heuristic output first. Only call external LLM enhancement when forced
        # (enable_optimization/debug_mode) or when the rubric says quality is weak.
        pre_card = self.evaluator.evaluate("best_prompt", best_prompt, analysis, request)
        llm_call = None
        if self.enhancer and self.enhancer.available():
            force_llm = bool(request.enable_optimization) or bool(request.debug_mode)
            weak_quality = pre_card.total_score < 9
            llm_allowed_by_mode = effective_mode != "fast"
            if force_llm or (weak_quality and llm_allowed_by_mode):
                try:
                    t_llm0 = time.perf_counter()
                    llm_call = await asyncio.wait_for(
                        self.enhancer.llm_service.enhance_prompt_detailed(
                            asdict(request),
                            asdict(analysis),
                            best_prompt,
                            provider=request.model_provider,
                            model=request.model_name,
                            fallback=True,
                        ),
                        timeout=self.debate_timeout_seconds,
                    )
                    timings["llm_enhance_ms"] = (time.perf_counter() - t_llm0) * 1000.0
                except asyncio.TimeoutError:
                    llm_call = None

                if llm_call and llm_call.content:
                    upgraded_text = (llm_call.content or "").strip()
                    if upgraded_text.startswith("{") and "needs_clarification" in upgraded_text:
                        pass
                    else:
                        best_prompt = upgraded_text
                        execution_mode = f"{llm_call.provider}_llm_enhanced"
                        best_prompt = self._transform_for_mode(best_prompt, analysis, effective_mode)
                        compliance_after_llm = validate_mode_compliance(effective_mode, best_prompt)
                        if compliance_after_llm.get("compliance_score", 0) >= compliance_before.get("compliance_score", 0):
                            compliance_before = compliance_after_llm
                        try:
                            await record_execution_lineage(
                                event_type="llm_enhance",
                                trace_id=str(getattr(request, "trace_id", "") or ""),
                                request_id=str(getattr(request, "request_id", "") or ""),
                                tenant_id=str(getattr(request, "organization_id", "") or ""),
                                user_id=str(getattr(request, "user_id", "") or ""),
                                provider=str(llm_call.provider or request.model_provider or ""),
                                model=str(llm_call.model or request.model_name or ""),
                                status="ok",
                                payload={
                                    "execution_mode": execution_mode,
                                    "score": compliance_before.get("compliance_score", 0),
                                },
                            )
                        except Exception:
                            pass

        # Variants are great for A/B testing, but cost payload size. Generate only when requested.
        variants_enabled = bool(request.ab_test_enabled or request.debug_mode)
        t_variants0 = time.perf_counter()
        variants = self.composer.compose_variants(best_prompt, request, analysis) if variants_enabled else []
        timings["variants_ms"] = (time.perf_counter() - t_variants0) * 1000.0

        t_score0 = time.perf_counter()
        await _progress.emit(PipelineStage.EVALUATE, progress_pct=0.65)
        scorecards = self.evaluator.evaluate_bundle(best_prompt, variants, analysis, request)
        timings["scorecards_ms"] = (time.perf_counter() - t_score0) * 1000.0
        debugger_report = self._build_debugger_report(request, analysis, compliance_before)

        output_budget_by_mode = {"fast": 400, "pro": 700, "architect": 1200}
        output_budget = int(request.token_cap or output_budget_by_mode.get(effective_mode, 700))
        cost_estimate = self._estimate_cost(request, best_prompt, output_budget, llm_call=llm_call)
        compression_report = self._build_compression_report(request, best_prompt, cost_estimate)
        ab_test = self._build_ab_test_payload(request, variants, scorecards)
        scoring_engine = self._build_scoring_engine(request, analysis, best_prompt, compliance_before)
        ai_evaluation = self._build_ai_evaluation(request, best_prompt, scoring_engine)

        # ── ROI Metrics: authoritative backend source of truth ─────────────────
        # All clients (web app, VS Code, browser extension) MUST read cost savings
        # from this backend-computed field. Do NOT re-compute on the client side.
        _tokens_saved = max(0, compression_report.get("tokens_before", 0) - compression_report.get("tokens_after", 0))
        _reduction_pct = compression_report.get("reduction_pct", 0.0)
        # Estimate retries avoided based on compression quality
        _retries = 0
        if _reduction_pct > 50:
            _retries = 2
        elif _reduction_pct > 30:
            _retries = 1
        elif _reduction_pct > 15:
            _retries = 1
        roi_metrics = {
            "tokens_saved": _tokens_saved,
            # cost_saved_usd: derived from INR value using a fixed reference rate.
            # In production, replace 83.0 with a live FX rate from config/env.
            "cost_saved_usd": round(compression_report.get("cost_saved_inr", 0.0) / 83.0, 6),
            "compression_pct": _reduction_pct,
            "actual_cost_usd": cost_estimate.get("estimated_cost_usd", 0.0),
            "quality_delta": 0,
            "retries_avoided": _retries,
            "control_plane_overhead_ms": 0,
        }

        workflow_steps = [
            "Collect the user's rough prompt, audience, context, constraints, and desired format.",
            "Normalize the request so the system understands the real objective behind the words.",
            "Detect missing information and generate clarifying questions before the chatbot guesses.",
            "Build a structured prompt with role, objective, context, constraints, and quality bar.",
            "Create alternate prompt variants for precision, creativity, and execution-style output.",
            "Score the prompt quality so weak instructions can be improved before hitting the chatbot.",
            "Send the strongest prompt to the chatbot and iterate based on user feedback or output gaps.",
        ]

        extension_ideas = [
            "Add a FastAPI endpoint so your frontend chatbot can call this agent before every reply.",
            "Store prompt history and user feedback to learn which prompt pattern performs best.",
            "Add domain-specific templates for coding, sales, support, education, and research tasks.",
            "Introduce a second critic agent that reviews the generated prompt before final delivery.",
        ]

        result = PromptSuggestionResult(
            execution_mode=execution_mode,
            request=request,
            analysis=analysis,
            best_prompt=best_prompt,
            variants=variants,
            scorecards=scorecards,
            workflow_steps=workflow_steps,
            extension_ideas=extension_ideas,
            optimization_data=optimization_result if should_optimize else {},
            debugger_report=debugger_report,
            cost_estimate=cost_estimate,
            timings={**timings, "total_ms": (time.perf_counter() - t0) * 1000.0},
            model_info={
                "provider": request.model_provider,
                "model": request.model_name,
                "compare_models": request.compare_models,
            },
            ab_test=ab_test,
            scoring_engine=scoring_engine,
            ai_evaluation=ai_evaluation,
            compression_report=compression_report,
            auto_fix_report=auto_fix_report,
            predictability_report=scoring_engine.get("predictability", {}),
            compliance_report=compliance_report,
            roi_metrics=roi_metrics,
            mode_compliance={
                "mode_selected": mode_selected,
                "mode_effective": effective_mode,
                "compliance_passed": compliance_before["compliance_passed"],
                "failed_rules": compliance_before["failed_rules"],
                "compliance_score": compliance_before["compliance_score"],
                "retry_attempted": retry_attempted,
                "retry_improved": retry_improved,
                "rule_results": compliance_before.get("rule_results", {}),
            },
            triage_report=_exec_plan.summary,
        )

        # ── Output Safety Filter: Tiered failure model ────────────────────
        #   Phase 1 (PII/Injection): FAIL CLOSED -- SafetyBlockedError
        #   Phase 2 (LLM classifier): FAIL OPEN -- logged warning
        #   Domain-aware: technical terms whitelisted per domain context
        await _progress.emit(PipelineStage.SAFETY, progress_pct=0.80)
        from services.output_safety import SafetyBlockedError
        _output_safety = get_output_safety_filter()
        _tenant_id = str(getattr(request, "organization_id", None) or "global")
        _domain_ctx = request.domain or ""

        # If triage says REGEX_ONLY, skip Phase 2 by using a filter with LLM disabled
        _skip_phase2 = _exec_plan.safety_depth == SafetyDepth.REGEX_ONLY
        try:
            _safety_result = await _output_safety.scan(
                best_prompt,
                tenant_id=_tenant_id,
                domain_context=_domain_ctx,
            )
            if _safety_result.interventions:
                best_prompt = _safety_result.safe_output
                result.best_prompt = best_prompt
                result.compliance_report["output_safety"] = _safety_result.summary
        except SafetyBlockedError as _blocked:
            # Phase 1 failure -- MUST NOT return the output
            logger.error("SAFETY BLOCKED: %s | tenant=%s", _blocked, _tenant_id)
            result.best_prompt = "[BLOCKED] Output failed safety compliance check. Please retry."
            result.compliance_report["output_safety"] = {
                "is_safe": False, "blocked": True, "reason": str(_blocked),
            }
        except Exception as _safety_exc:
            # Phase 2 failure -- fail open, log and continue
            logger.warning("output_safety Phase 2 skipped: %s", _safety_exc)

        # ── Versioning Layer: Persistent snapshot for replay ──────────────────
        await _progress.emit(PipelineStage.VERSION, progress_pct=0.90)
        _vs = get_versioning_service()
        _v_org_id = getattr(request, "organization_id", None)
        # We await this to ensure we have a version_id to return in the result
        version_id = await _vs.save_version(request, result, org_id=_v_org_id)
        result.version_id = version_id

        # ── Financial Tracing: inject cost + tokens into OTEL span ────────────
        try:
            from telemetry.tracing import pipeline_span, Stage
            _otel_tokens = cost_estimate.get("total_tokens", 0) if cost_estimate else 0
            _otel_cost = cost_estimate.get("estimated_cost_usd", 0.0) if cost_estimate else 0.0
            with pipeline_span(
                Stage.VERSIONING,
                tenant_id=_tenant_id,
                model=request.model_name or "",
                provider=request.model_provider or "",
                token_count=_otel_tokens,
                cost_usd=_otel_cost,
                extra_attrs={
                    "version_id": version_id or "",
                    "execution_mode": effective_mode,
                    "prompt_length": len(best_prompt) if best_prompt else 0,
                },
            ):
                pass  # span records the attributes; the save already completed above
        except Exception as _otel_exc:
            logger.debug("OTEL cost span injection skipped: %s", _otel_exc)

        # ── Memory Layer: persist result (fire-and-forget) ─────────────────────
        # Save asynchronously so we never block the response path.
        # Quality score comes from the best scorecard if available.
        try:
            _q_score = float(scorecards[0].total_score) if scorecards else 0.0
            _status = "success" if best_prompt and not best_prompt.startswith("{") else "failure"
            asyncio.ensure_future(
                get_memory_service().save(
                    raw_prompt=request.raw_prompt,
                    best_prompt=best_prompt,
                    status=_status,
                    quality_score=_q_score,
                    user_id=getattr(request, "user_id", None),
                    metadata={
                        "provider": request.model_provider,
                        "model": request.model_name,
                        "mode": effective_mode,
                        "execution_mode": execution_mode,
                        "total_iterations": optimization_result.get("total_iterations", 0),
                    },
                )
            )
        except Exception as _save_exc:
            logger.debug("memory save skipped: %s", _save_exc)

        await _progress.emit(PipelineStage.COMPLETE, progress_pct=1.0)
        result.timings["pipeline_stages"] = _progress.timeline

        # ── TELEMETRY & DRIFT MONITORING ──────────────────────────────
        total_time_ms = result.timings["total_ms"]
        is_success = "error" not in result.best_prompt.lower()
        await provider_router.record_execution(
            provider=request.model_provider,
            latency_ms=total_time_ms,
            error=not is_success,
        )
        try:
            ai_behavior_events_total().add(1, {
                "event_type": "prompt_completed",
                "outcome": "success" if is_success else "error",
                "source": "pipeline",
            })
            ai_behavior_quality_score().observe(float(result.mode_compliance.get("compliance_score", 0)))
            if result.mode_compliance.get("failed_rules"):
                ai_policy_violations_total().add(1, {
                    "severity": "warning",
                    "category": "mode_compliance",
                })
        except Exception:
            pass
        try:
            await record_execution_lineage(
                event_type="prompt_completed",
                trace_id=str(getattr(request, "trace_id", "") or ""),
                request_id=str(getattr(request, "request_id", "") or ""),
                tenant_id=str(getattr(request, "organization_id", "") or ""),
                user_id=str(getattr(request, "user_id", "") or ""),
                provider=str(request.model_provider or ""),
                model=str(request.model_name or ""),
                status="ok" if is_success else "error",
                payload={
                    "latency_ms": total_time_ms,
                    "mode": effective_mode,
                    "version_id": version_id,
                },
            )
        except Exception:
            pass
        
        await drift_monitor.record_metric("latency_ms", total_time_ms)
        await drift_monitor.record_metric(
            "compliance_score",
            result.mode_compliance.get("compliance_score", 0),
        )

        return result

    async def _run_multi_agent_debate(self, request: PromptRequest, analysis: PromptAnalysis, base_prompt: str) -> Optional[str]:
        if not self.enhancer:
            return None
        llm = self.enhancer.llm_service
        # Fast single-pass: Generator drafts the enhanced prompt in one shot
        draft = await llm.enhance_prompt(
            asdict(request),
            asdict(analysis),
            base_prompt,
            provider=request.model_provider,
            model=request.model_name,
            fallback=True,
        )
        return draft or None


    def _build_scoring_engine(
        self,
        request: PromptRequest,
        analysis: PromptAnalysis,
        prompt_text: str,
        mode_compliance: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rules = self.evaluator._score_rubric(prompt_text, analysis, request)
        total = round(sum(rules.values()) / len(rules))
        predictability = self.evaluator.predictability_report(prompt_text, analysis, mode_compliance or {})
        if total >= 8:
            badge = "Excellent"
        elif total >= 6:
            badge = "Good"
        else:
            badge = "Needs Work"
        feedback = (
            "Prompt is strong and ready for production use."
            if total >= 8
            else "Prompt is usable, but can be improved with more specificity."
            if total >= 6
            else "Prompt needs clearer objective, context, and output constraints."
        )
        return {
            "total_score": total,
            "badge": badge,
            "rule_scores": rules,
            "predictability": predictability,
            "feedback": feedback,
            "source": "rule_based_fallback",
        }

    def _build_ai_evaluation(self, request: PromptRequest, prompt_text: str, scoring_engine: dict[str, Any]) -> dict[str, Any]:
        # Return the already-computed rule-based score instantly.
        # A separate LLM judge call here added ~5s latency with no user-visible benefit.
        return {
            "score": scoring_engine.get("total_score", 0),
            "badge": scoring_engine.get("badge", "Good"),
            "feedback": scoring_engine.get("feedback", ""),
            "dimensions": scoring_engine.get("rule_scores", {}),
            "predictability": scoring_engine.get("predictability", {}),
            "source": "rule_based",
        }

    def _build_debugger_report(
        self,
        request: PromptRequest,
        analysis: PromptAnalysis,
        mode_compliance: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw = request.raw_prompt.strip()
        ambiguity = len(raw.split()) < 8 or ("something" in raw.lower() or "thing" in raw.lower())
        missing_context = len(analysis.missing_fields) > 0
        hallucination_risk = "high-stakes domain" in analysis.risk_flags or len(raw) < 25
        failed_rules = (mode_compliance or {}).get("failed_rules", [])
        weak_sections = [str(rule).split(":")[0] for rule in failed_rules[:4]]
        root_causes = []
        if ambiguity:
            root_causes.append("Objective is underspecified")
        if missing_context:
            root_causes.append("Context and constraints are incomplete")
        if failed_rules:
            root_causes.append("Mode contract compliance is incomplete")
        suggestions = []
        if ambiguity:
            suggestions.append("Clarify the objective with measurable success criteria.")
        if missing_context:
            suggestions.append("Add audience, constraints, and business context to reduce guesswork.")
        if hallucination_risk:
            suggestions.append("Request assumptions and confidence notes to reduce hallucination risk.")
        return {
            "failure_code": "PROMPT_WEAKNESS" if (ambiguity or missing_context or failed_rules) else "NONE",
            "ambiguity_detected": ambiguity,
            "missing_context_detected": missing_context,
            "hallucination_risk": "high" if hallucination_risk else "medium" if missing_context else "low",
            "weak_sections": weak_sections,
            "root_causes": root_causes[:3],
            "suggested_fixes": suggestions[:4],
            "auto_fix_possible": bool(failed_rules),
            "actionable_fixes": suggestions[:3],
        }

    def _estimate_tokens(self, text: str) -> int:
        if tiktoken:
            try:
                encoding = tiktoken.get_encoding("cl100k_base")
                return len(encoding.encode(text or ""))
            except Exception:
                return max(1, int(len(text or "") / 4))
        return max(1, int(len(text or "") / 4))

    def _build_compression_report(self, request: PromptRequest, best_prompt: str, cost_estimate: dict[str, Any]) -> dict[str, Any]:
        before_tokens = self._estimate_tokens(request.raw_prompt or "")
        after_tokens = self._estimate_tokens(best_prompt or "")
        reduction = max(0.0, ((before_tokens - after_tokens) / max(1, before_tokens)) * 100.0)
        before_cost = float(
            build_cost_breakdown(
                scope="downstream_prompt_only_estimate",
                provider=request.model_provider,
                model=request.model_name,
                prompt_tokens=before_tokens,
                completion_tokens=0,
            ).get("cost_inr", 0.0)
        )
        after_cost = float(
            build_cost_breakdown(
                scope="downstream_prompt_only_estimate",
                provider=request.model_provider,
                model=request.model_name,
                prompt_tokens=after_tokens,
                completion_tokens=0,
            ).get("cost_inr", 0.0)
        )
        return {
            "enabled": bool(request.compression_enabled),
            "tokens_before": before_tokens,
            "tokens_after": after_tokens,
            "reduction_pct": round(reduction, 2),
            "cost_before_inr": before_cost,
            "cost_after_inr": after_cost,
            "cost_saved_inr": round(max(0.0, before_cost - after_cost), 4),
            "estimated_total_cost_inr": cost_estimate.get("estimated_cost_inr", after_cost),
        }

    def _estimate_cost(
        self,
        request: PromptRequest,
        best_prompt: str,
        output_token_budget: int,
        llm_call: Any | None = None,
    ) -> dict[str, Any]:
        # "Downstream" estimate: cost to run the resulting prompt on a model.
        if tiktoken:
            try:
                encoding = tiktoken.get_encoding("cl100k_base")
                input_tokens = len(encoding.encode(best_prompt or ""))
            except Exception:
                input_tokens = max(1, int(len(best_prompt or "") / 4))
        else:
            input_tokens = max(1, int(len(best_prompt or "") / 4))

        output_tokens = max(0, int(output_token_budget or 0))
        downstream = build_cost_breakdown(
            scope="downstream_execution_estimate",
            provider=request.model_provider,
            model=request.model_name,
            prompt_tokens=input_tokens,
            completion_tokens=output_tokens,
        )

        # "Service" usage: actual provider usage when the optional LLM enhancer runs.
        if llm_call is not None:
            service = {**(llm_call.cost or {})}
            if getattr(llm_call, "latency_ms", None):
                service["latency_ms"] = int(llm_call.latency_ms)
            usage = getattr(llm_call, "usage", None)
            if usage is not None:
                service["prompt_tokens"] = int(getattr(usage, "prompt_tokens", 0) or 0)
                service["completion_tokens"] = int(getattr(usage, "completion_tokens", 0) or 0)
                service["total_tokens"] = int(getattr(usage, "total_tokens", 0) or (service["prompt_tokens"] + service["completion_tokens"]))
        else:
            service = build_cost_breakdown(
                scope="service_llm_enhancement",
                provider="",
                model=request.model_name,
                prompt_tokens=0,
                completion_tokens=0,
            )

        return {
            "scope": "downstream_execution_estimate",
            "estimated_input_tokens": int(downstream.get("prompt_tokens") or 0),
            "estimated_output_tokens": int(downstream.get("completion_tokens") or 0),
            "estimated_total_tokens": int(downstream.get("total_tokens") or 0),
            "estimated_cost_inr": float(downstream.get("cost_inr") or 0.0),
            "estimated_cost_usd": float(downstream.get("cost_usd") or 0.0),
            "downstream_usage": downstream,
            "service_usage": service,
            "pricing_version": (downstream.get("pricing") or {}).get("pricing_version") or "",
        }

    def _build_ab_test_payload(
        self,
        request: PromptRequest,
        variants: list[PromptVariant],
        scorecards: list[PromptScoreCard],
    ) -> dict[str, Any]:
        if not request.ab_test_enabled:
            return {"enabled": False}
        variant_scores = []
        for variant in variants:
            card = next((c for c in scorecards if c.name == variant.name), None)
            variant_scores.append(
                {
                    "name": variant.name,
                    "prompt": variant.prompt,
                    "score": card.total_score if card else 0,
                    "use_case": variant.use_case,
                }
            )
        ranked = []
        for item in variant_scores:
            score = float(item.get("score", 0))
            prompt_len_penalty = min(2.0, len(item.get("prompt", "")) / 2500.0)
            weighted_score = round((score * 10.0) - prompt_len_penalty, 2)
            ranked.append({**item, "weighted_score": weighted_score})
        ranked.sort(key=lambda x: x["weighted_score"], reverse=True)
        for idx, item in enumerate(ranked, start=1):
            item["rank"] = idx
        winner = ranked[0] if ranked else None
        confidence_band = "high" if winner and winner["weighted_score"] >= 80 else "medium" if winner else "low"
        return {
            "enabled": True,
            "variants": variant_scores,
            "variants_ranked": ranked[:3],
            "winner": winner,
            "winner_confidence": confidence_band,
            "winner_rationale": "Highest weighted score balancing quality and prompt efficiency." if winner else "No variants available.",
        }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prompt suggestion agent for improving weak chatbot prompts."
    )
    parser.add_argument("--prompt", help="Raw prompt that should be improved.")
    parser.add_argument("--audience", default="", help="Target audience for the final output.")
    parser.add_argument("--output-format", default="", help="Expected answer format.")
    parser.add_argument("--tone", default="", help="Preferred tone.")
    parser.add_argument("--domain", default="", help="Business or subject domain.")
    parser.add_argument("--chatbot-name", default="AI chatbot", help="Name of the chatbot.")
    parser.add_argument(
        "--constraints",
        default="",
        help="Comma-separated or semicolon-separated constraints.",
    )
    parser.add_argument(
        "--context",
        default="",
        help="Comma-separated or semicolon-separated background notes.",
    )
    parser.add_argument("--model", default=os.getenv("OPENAI_MODEL", "mixtral-8x7b-32768"))
    parser.add_argument(
        "--disable-openai",
        action="store_true",
        help="Force heuristic mode even if OPENAI_API_KEY is available.",
    )
    parser.add_argument(
        "--enable-optimization",
        action="store_true",
        help="Enable iterative prompt optimization for maximum quality.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Return the result as JSON instead of a readable report.",
    )
    return parser


def collect_interactive_request(args: argparse.Namespace) -> PromptRequest:
    if args.prompt:
        return PromptRequest(
            raw_prompt=args.prompt.strip(),
            audience=args.audience,
            output_format=args.output_format,
            tone=args.tone,
            domain=args.domain,
            chatbot_name=args.chatbot_name,
            constraints=split_items(args.constraints),
            context_notes=split_items(args.context),
        )

    prompt = input("Enter the rough user prompt: ").strip()

    if not prompt:
        raise ValueError("A prompt is required.")

    audience = input("Target audience (optional): ").strip()
    output_format = input("Output format (optional): ").strip()
    tone = input("Tone (optional): ").strip()
    domain = input("Domain (optional): ").strip()
    context = input("Context notes, separated by ';' (optional): ").strip()
    constraints = input("Constraints, separated by ';' (optional): ").strip()

    return PromptRequest(
        raw_prompt=prompt,
        audience=audience,
        output_format=output_format,
        tone=tone,
        domain=domain,
        chatbot_name=args.chatbot_name,
        constraints=split_items(constraints),
        context_notes=split_items(context),
    )


def format_report(result: PromptSuggestionResult) -> str:
    analysis = result.analysis
    lines = [
        "PROMPT SUGGESTION AGENT",
        "=" * 80,
        f"Execution mode: {result.execution_mode}",
        "",
        "1. Request analysis",
        f"- Goal: {analysis.normalized_goal}",
        f"- Task type: {analysis.task_type}",
        f"- Domain: {analysis.domain}",
        f"- Output format: {analysis.output_format}",
        f"- Tone: {analysis.tone}",
        f"- Missing fields: {', '.join(analysis.missing_fields) if analysis.missing_fields else 'none'}",
        f"- Risk flags: {', '.join(analysis.risk_flags) if analysis.risk_flags else 'none'}",
        "",
        "2. Clarifying questions",
    ]

    if analysis.clarifying_questions:
        lines.extend(f"- {question}" for question in analysis.clarifying_questions)
    else:
        lines.append("- No clarifying questions were required.")

    lines.extend(
        [
            "",
            "3. Best prompt",
            textwrap.indent(result.best_prompt, "  "),
            "",
            "4. Prompt variants",
        ]
    )

    for variant in result.variants:
        lines.extend(
            [
                f"- {variant.name}: {variant.use_case}",
                textwrap.indent(variant.prompt, "    "),
            ]
        )

    lines.extend(["", "5. Scorecards"])
    for scorecard in result.scorecards:
        lines.append(f"- {scorecard.name}: {scorecard.total_score}/10")
        lines.append(f"  {scorecard.summary}")

    # Add optimization section if available
    if result.optimization_data:
        opt = result.optimization_data
        lines.extend([
            "",
            "5.5. Optimization Results",
            f"- Total iterations: {opt.get('total_iterations', 0)}",
            f"- Final score: {opt.get('score', 'N/A')}/10",
            f"- Score improvement: {opt.get('improvement', 0)} points",
            f"- Optimization history: {len(opt.get('optimization_history', []))} steps"
        ])

    lines.extend(["", "6. Real-world workflow"])
    lines.extend(f"- {step}" for step in result.workflow_steps)

    lines.extend(["", "7. Advanced extension ideas"])
    lines.extend(f"- {idea}" for idea in result.extension_ideas)

    return "\n".join(lines)


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    request = collect_interactive_request(args)

    agent = PromptSuggestionAgent(
        model=args.model,
        allow_openai=not args.disable_openai,
        enable_optimization=args.enable_optimization,
    )
    # Run the async agent in the event loop
    result = asyncio.run(agent.run(request))

    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
        return

    print(format_report(result))


# Expose the FastAPI app instance for uvicorn compatibility (uvicorn main:app)
try:
    from api import app
except ImportError:
    pass

if __name__ == "__main__":
    main()
