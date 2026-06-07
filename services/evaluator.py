from typing import Any
import re
from domain.models import PromptRequest, PromptAnalysis, PromptScoreCard, PromptVariant
from llm_service import LLMService

class PromptEvaluator:
    def __init__(self, llm_service: LLMService | None = None):
        if llm_service is None:
            from llm_service import get_llm_service

            self.llm_service = get_llm_service()
        else:
            self.llm_service = llm_service

    def _score_rubric(
        self,
        prompt_text: str,
        analysis: PromptAnalysis,
        request: PromptRequest,
    ) -> dict[str, int]:
        lowered = prompt_text.lower()
        context_count = len([note for note in (request.context_notes or []) if note and note.strip()])
        constraint_count = len([item for item in (request.constraints or []) if item and item.strip()])
        provided_fields = sum(
            1
            for value in [
                request.audience,
                request.output_format,
                request.tone,
                request.domain,
                request.competitive_context,
                request.channel_focus,
                request.budget_resources,
                request.differentiation,
            ]
            if isinstance(value, str) and value.strip()
        )

        clarity = 5
        if len(request.raw_prompt.split()) >= 10:
            clarity += 2
        if "primary objective:" in lowered:
            clarity += 2
        if any(token in lowered for token in ["step", "checklist", "deliver", "outcome"]):
            clarity += 1
        if "trade-off" in lowered or "tradeoff" in lowered:
            clarity += 1
        if "assumption" in lowered and "decision" in lowered:
            clarity += 1

        specificity = 3 + min(4, provided_fields)
        if context_count > 0:
            specificity += 1
        if constraint_count > 0:
            specificity += 1
        specificity = min(10, specificity)

        context_completeness = max(1, 10 - (len(analysis.missing_fields) * 2))
        if context_count > 0:
            context_completeness = min(10, context_completeness + 1)

        constraint_quality = 4
        if "constraints:" in lowered:
            constraint_quality += 2
        if "hard requirements:" in lowered:
            constraint_quality += 2
        if constraint_count >= 2:
            constraint_quality += 1
        if "risk handling:" in lowered:
            constraint_quality += 1
        if "trade-offs and priorities" in lowered or (
            "trade-off" in lowered and "priorities" in lowered
        ):
            constraint_quality += 2
        if "assumptions to decisions" in lowered:
            constraint_quality += 2
        constraint_quality = min(10, constraint_quality)

        output_control = 4
        if request.output_format.strip():
            output_control += 2
        if "output format:" in lowered:
            output_control += 2
        if "working process:" in lowered:
            output_control += 1
        if "quality bar:" in lowered:
            output_control += 1
        if "measurable outputs" in lowered:
            output_control += 2
        if "architectural reasoning" in lowered or "architectural constraints" in lowered:
            output_control += 2
        if any(
            token in lowered
            for token in ["acceptance criteria", "verification checklist", "success in checkable"]
        ):
            output_control += 1
        if "go-to-market and positioning" in lowered:
            output_control += 1
        if "differentiation" in lowered and "channel focus" in lowered:
            specificity = min(10, specificity + 1)
        output_control = min(10, output_control)

        return {
            "clarity": max(1, min(10, clarity)),
            "specificity": max(1, min(10, specificity)),
            "context_completeness": max(1, min(10, context_completeness)),
            "constraint_quality": max(1, min(10, constraint_quality)),
            "output_control": max(1, min(10, output_control)),
        }

    def evaluate(
        self,
        name: str,
        prompt_text: str,
        analysis: PromptAnalysis,
        request: PromptRequest,
    ) -> PromptScoreCard:
        scores = self._score_rubric(prompt_text, analysis, request)
        total_score = round(sum(scores.values()) / len(scores))

        missing_context = ", ".join(analysis.missing_fields) if analysis.missing_fields else "none"
        summary = (
            f"Rule-based rubric score: {total_score}/10. "
            f"Remaining input gaps: {missing_context}."
        )

        return PromptScoreCard(
            name=name,
            total_score=total_score,
            criterion_scores=scores,
            summary=summary,
        )

    def evaluate_bundle(
        self,
        best_prompt: str,
        variants: list[PromptVariant],
        analysis: PromptAnalysis,
        request: PromptRequest,
    ) -> list[PromptScoreCard]:
        # Use fast rule-based scoring only -- LLM judging per variant added 25s+ latency
        # with no meaningful benefit to the user-facing result.
        prompt_set = [("best_prompt", best_prompt)] + [(variant.name, variant.prompt) for variant in variants]
        return [self.evaluate(name, text, analysis, request) for name, text in prompt_set]

    def predictability_report(
        self,
        prompt_text: str,
        analysis: PromptAnalysis,
        mode_compliance: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        text = (prompt_text or "").strip()
        lowered = text.lower()
        compliance = mode_compliance or {}
        failed_rules = compliance.get("failed_rules", [])
        compliance_score = float(compliance.get("compliance_score", 0) or 0)

        section_headers = re.findall(r"(?m)^\s*[A-Z][A-Za-z0-9 /()_-]{2,}:\s*$", text)
        bullet_lines = re.findall(r"(?m)^\s*(?:[-*]|\d+\.)\s+.+$", text)
        has_structure = len(section_headers) >= 3 and len(bullet_lines) >= 3
        structure_score = 90 if has_structure else 60 if section_headers else 40
        if any("empty" in str(rule).lower() for rule in failed_rules):
            structure_score = max(20, structure_score - 25)

        risk_tokens = ["assume", "guess", "maybe", "could", "might", "unknown", "not provided"]
        risk_count = sum(lowered.count(tok) for tok in risk_tokens)
        if risk_count >= 8 or any("hallucination" in str(rule).lower() for rule in failed_rules):
            hallucination_risk = "high"
        elif risk_count >= 4 or len(analysis.missing_fields) >= 3:
            hallucination_risk = "medium"
        else:
            hallucination_risk = "low"

        consistency_score = int(round((compliance_score * 0.6) + (structure_score * 0.4)))
        consistency_score = max(0, min(100, consistency_score))
        if consistency_score >= 85 and hallucination_risk == "low":
            reliability = "high"
        elif consistency_score >= 65:
            reliability = "medium"
        else:
            reliability = "low"

        return {
            "consistency_pct": consistency_score,
            "hallucination_risk": hallucination_risk,
            "structure_reliability": reliability,
        }


def validate_mode_compliance(mode: str, prompt_text: str) -> dict[str, Any]:
    text = (prompt_text or "").strip()
    lowered = text.lower()
    words = re.findall(r"\b\w+\b", text)
    word_count = len(words)
    failed_rules: list[str] = []
    checks: dict[str, bool] = {}

    section_headers = re.findall(r"(?m)^\s{0,3}(?:#{1,6}\s+.+|\d+\.\s+.+|[A-Z][A-Za-z /-]{2,}:)\s*$", text)
    section_count = len(section_headers)
    step_lines = re.findall(r"(?m)^\s*(?:[-*]|\d+\.)\s+", text)
    step_count = len(step_lines)

    def _check(name: str, ok: bool, reason: str) -> None:
        checks[name] = ok
        if not ok:
            failed_rules.append(reason)

    canonical_mode = (mode or "").lower().strip()

    if canonical_mode == "fast":
        _check("word_count_lt_300", word_count < 300, "FAST requires fewer than 300 words")
        _check("no_sections", section_count == 0, "FAST must not contain sectioned headings")
        _check("step_count_le_3", step_count <= 3, "FAST allows at most 3 steps")
        has_assumptions = "assumption" in lowered
        has_critical = "critical" in lowered or "only if needed" in lowered
        _check("assumptions_only_if_critical", (not has_assumptions) or has_critical, "FAST should avoid assumptions unless explicitly critical")

    elif canonical_mode == "pro":
        _check("sections_ge_3", section_count >= 3, "PRO requires at least 3 sections")
        _check("includes_assumptions", "assumption" in lowered, "PRO must include assumptions")
        detail_keywords = ["implementation", "endpoint", "schema", "api", "config", "test", "deployment", "migration"]
        _check("includes_implementation_detail", any(k in lowered for k in detail_keywords), "PRO must include implementation details")
        decision_explained = ("decision" in lowered and any(k in lowered for k in ["because", "therefore", "so that", "why"]))
        _check("decision_explained", decision_explained, "PRO must explain at least one decision")

    elif canonical_mode == "architect":
        bullet_lines = [ln.strip() for ln in text.splitlines() if re.match(r"^\s*(?:[-*]|\d+\.)\s+", ln)]

        def _normalized_line(ln: str) -> str:
            base = re.sub(r"^\s*(?:[-*]|\d+\.)\s*", "", ln.lower().strip())
            base = re.sub(r"\s+", " ", base)
            return re.sub(r"[^a-z0-9 %:/._-]", "", base)

        def _line_similarity(left: str, right: str) -> float:
            a = set(_normalized_line(left).split())
            b = set(_normalized_line(right).split())
            if not a or not b:
                return 0.0
            return len(a & b) / max(len(a), len(b))

        required_sections = [
            "goal",
            "system boundary",
            "system type assumption",
            "scale assumptions",
            "priority resolution",
            "data contract",
            "primary persona",
            "backend scope",
            "agent consensus protocol",
            "formal protocol success criteria",
            "observability and logging",
            "routing constraints",
            "byzantine tolerance threshold",
            "evaluation metrics definition",
            "decisions",
            "trade",
            "failure mode",
            "mitigation",
            "success metric",
            "winner",
        ]
        _check("all_required_sections", all(token in lowered for token in required_sections), "ARCHITECT requires all mandatory sections")
        persona_defined = any(k in lowered for k in ["persona", "user", "audience"]) and any(k in lowered for k in ["senior", "junior", "manager", "engineer", "operator", "analyst", "founder", "lead"])
        _check("persona_defined", persona_defined, "ARCHITECT must define a clear user persona with role/seniority")
        boundary_defined = any(k in lowered for k in ["system boundary", "scope", "in scope", "out of scope"]) and any(k in lowered for k in ["api", "extension", "sdk", "service"])
        _check("boundary_defined", boundary_defined, "ARCHITECT must define system boundary (in/out of scope)")
        system_type_defined = any(k in lowered for k in ["distributed backend", "simulation", "blockchain", "consensus", "system model"])
        _check("system_type_defined", system_type_defined, "ARCHITECT must define system type assumption (e.g., distributed backend vs simulation/blockchain)")
        scale_assumptions_defined = any(k in lowered for k in ["scale assumptions", "agents", "concurrent", "throughput", "qps"]) and bool(re.search(r"\b\d+(?:k|000)?\b", lowered))
        _check("scale_assumptions_defined", scale_assumptions_defined, "ARCHITECT must define scale assumptions (agent/request volume)")
        io_defined = ("input" in lowered and "output" in lowered) and any(k in lowered for k in ["raw_prompt", "best_prompt", "score", "compliance", "schema"])
        _check("io_defined", io_defined, "ARCHITECT must define optimizer inputs and outputs")
        backend_defined = any(k in lowered for k in ["endpoint", "api", "schema", "database", "service"])
        _check("backend_defined", backend_defined, "ARCHITECT must define backend scope (API/schema/database/service)")
        consensus_protocol_defined = any(k in lowered for k in ["consensus", "quorum", "majority", "veto", "agreement"])
        _check("consensus_protocol_defined", consensus_protocol_defined, "ARCHITECT must define explicit agent consensus protocol")
        priority_resolution_defined = any(k in lowered for k in ["priority resolution", "prioritize", "conflicts with", "trade-off"]) and any(k in lowered for k in ["safety", "correctness", "business", "gtm"])
        _check("priority_resolution_defined", priority_resolution_defined, "ARCHITECT must resolve business-vs-protocol priority explicitly")
        formal_protocol_criteria_defined = (
            any(k in lowered for k in ["fault tolerance", "byzantine", "f < n/3"])
            and any(k in lowered for k in ["o(n^2)", "message bounds", "messages per round"])
            and any(k in lowered for k in ["convergence", "rounds", "finalize"])
        )
        _check("formal_protocol_criteria_defined", formal_protocol_criteria_defined, "ARCHITECT must include formal protocol criteria (fault threshold, message bounds, convergence)")
        observability_defined = any(k in lowered for k in ["observability", "logging", "trace", "metrics", "correlation_id", "telemetry"])
        _check("observability_defined", observability_defined, "ARCHITECT must define observability/logging requirements")
        route_logic_defined = (
            ("fast" in lowered and "pro" in lowered and "architect" in lowered)
            and any(k in lowered for k in ["trigger", "when", "if", "criteria"])
        )
        _check("route_logic_defined", route_logic_defined, "ARCHITECT must define explicit FAST/PRO/ARCHITECT routing triggers")
        routing_constraints_defined = any(k in lowered for k in ["latency", "p95", "cost", "budget"]) and bool(re.search(r"\b\d+(?:\.\d+)?\s*(?:ms|s|%|\$|usd|inr)\b", lowered))
        _check("routing_constraints_defined", routing_constraints_defined, "ARCHITECT must define latency/cost routing constraints with thresholds")
        byzantine_threshold_defined = any(k in lowered for k in ["byzantine", "f < n/3", "n/3", "adversarial"]) and bool(re.search(r"\b(?:n/3|f\s*<\s*n/3|\d+\s*%)\b", lowered))
        _check("byzantine_threshold_defined", byzantine_threshold_defined, "ARCHITECT must define failure threshold (e.g., Byzantine tolerance f < n/3)")
        token_phrase_present = any(
            phrase in lowered for phrase in [
                "token budget",
                "token limit",
                "token limits",
                "max tokens",
                "maximum tokens",
                "output tokens",
                "token cap",
            ]
        )
        token_constraints_defined = token_phrase_present and bool(
            re.search(r"\b\d+(?:\s*-\s*\d+)?(?:\s+\w+){0,3}\s*tokens?\b", lowered)
        )
        _check("token_constraints_defined", token_constraints_defined, "ARCHITECT must define token constraints (budget/limit/cap) with threshold")
        compression_rule_defined = (
            any(k in lowered for k in ["compression", "compress", "reduction"])
            and bool(re.search(r"\b\d+(?:\.\d+)?(?:\s*[-–]\s*\d+(?:\.\d+)?)?\s*(?:%|percent)", lowered))
            and any(k in lowered for k in ["dedupe", "sentence fusion", "truncate", "caps"])
        )
        _check("compression_rule_defined", compression_rule_defined, "ARCHITECT must define prompt compression method with measurable reduction target")
        evaluation_defined = any(k in lowered for k in ["scoring", "score", "rubric", "weight", "metric", "formula"]) and bool(re.search(r"\b\d+(?:\.\d+)?\s*%", lowered))
        _check("evaluation_defined", evaluation_defined, "ARCHITECT must define how evaluation/scoring works")
        scoring_formula_scale_defined = (
            any(sig in lowered for sig in ["0-100", "0 to 100", "/100", "out of 100", "100-point"])
            and ("formula" in lowered or "weighted" in lowered)
        )
        _check("scoring_formula_scale_defined", scoring_formula_scale_defined, "ARCHITECT must define explicit scoring formula and 0-100 scale")
        tradeoff_winner = ("trade-off" in lowered or "tradeoff" in lowered or "trade-offs" in lowered) and any(k in lowered for k in ["wins", "winner", "we choose", "selected"]) and any(k in lowered for k in ["because", "why"])
        _check("tradeoff_winner_why", tradeoff_winner, "ARCHITECT trade-offs must state winner and why")
        failure_mitigation = ("failure mode" in lowered or "failure modes" in lowered) and ("mitigation" in lowered or "fallback" in lowered)
        _check("failure_mode_plus_mitigation", failure_mitigation, "ARCHITECT must include at least one failure mode with mitigation")
        failure_section_nonempty = bool(re.search(r"failure modes? and mitigations?:\s*(?:\n\s*-\s*.+)+", lowered, flags=re.IGNORECASE))
        _check("failure_section_nonempty", failure_section_nonempty, "ARCHITECT failure modes section cannot be empty")
        measurable = (
            bool(re.search(r"\b\d+(?:\.\d+)?\s*(?:%|ms|s|m|h|days?|weeks?|months?)\b", lowered))
            and any(k in lowered for k in ["conversion", "completion", "latency", "error rate", "retention", "adoption", "p95", "throughput", "success metric"])
        )
        _check("metrics_measurable", measurable, "ARCHITECT must include measurable conversion/system/adoption metrics with numeric thresholds and timeframe")
        success_metrics_nonempty = bool(re.search(r"success metrics?:\s*(?:\n\s*-\s*.+)+", lowered, flags=re.IGNORECASE))
        _check("success_metrics_nonempty", success_metrics_nonempty, "ARCHITECT success metrics section cannot be empty")
        high_similarity_pairs = 0
        for i, left in enumerate(bullet_lines):
            for right in bullet_lines[i + 1:]:
                if _line_similarity(left, right) >= 0.85:
                    high_similarity_pairs += 1
        repetition_ratio = (high_similarity_pairs / max(1, len(bullet_lines))) if bullet_lines else 0.0
        _check("low_repetition", repetition_ratio <= 0.2, "ARCHITECT should avoid repeated bullets across sections")
        generic_patterns = ["it depends", "best practice", "as needed", "as appropriate", "various factors"]
        _check("no_generic_statements", not any(p in lowered for p in generic_patterns), "ARCHITECT should avoid generic statements")
    else:
        _check("known_mode", False, f"Unknown mode '{canonical_mode}' for compliance validation")

    passed = all(checks.values()) if checks else False
    score = round((sum(1 for v in checks.values() if v) / len(checks)) * 100, 1) if checks else 0.0
    return {
        "mode": canonical_mode,
        "compliance_passed": passed,
        "compliance_score": score,
        "failed_rules": failed_rules,
        "rule_results": checks,
        "word_count": word_count,
        "section_count": section_count,
    }


class OpenAIPromptEnhancer:
    def __init__(self, model: str = "gpt-4") -> None:
        self.model = model
        from llm_service import get_llm_service

        # Shared singleton to avoid per-request AsyncClient churn.
        self.llm_service = get_llm_service()

    def available(self) -> bool:
        return self.llm_service.is_openai_available() or self.llm_service.is_groq_available()

    async def upgrade_prompt(
        self,
        request: PromptRequest,
        analysis: PromptAnalysis,
        base_prompt: str,
    ) -> str | None:
        from dataclasses import asdict
        request_data = asdict(request)
        analysis_data = asdict(analysis)

        # Try to enhance with available LLMs
        return await self.llm_service.enhance_prompt(request_data, analysis_data, base_prompt, provider=request.model_provider)
