"""
services/measured_eval.py
─────────────────────────────────────────────────────────────
Measured Evaluation Pipeline

Replaces proxy/heuristic ROI scoring with a two-stage evaluation
that produces evidence_class: "measured" outputs accepted by the
trust_assurance and shadow-gating layers.

Architecture:
  Stage 1 – LLM-as-Judge:  ask a cheap model to score the baseline
            and optimized prompt on the same 5-dimension rubric
            (clarity, specificity, context_completeness,
             constraint_quality, output_control) against a concrete
             task description.  Returns numeric scores + reasoning.

  Stage 2 – Delta Audit:   compute cost Δ, quality Δ, latency Δ
            and emit a fully typed EvalResult that workflow_roi.py
            can consume directly as evidence_class: "measured".

The pipeline is async and non-blocking.  Errors degrade gracefully
to the existing heuristic proxy so no regression is introduced.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Optional

from services.outcome_eval import (
    OutcomeEvalResult,
    OutcomeEvaluator,
    WorkflowKPI,
    BusinessOutcome,
    FailureEvent,
    FailureType,
    FailureSeverity
)

logger = logging.getLogger(__name__)

# ── Rubric dimensions ────────────────────────────────────────────────────────
RUBRIC_DIMENSIONS = [
    "clarity",
    "specificity",
    "context_completeness",
    "constraint_quality",
    "output_control",
]

JUDGE_SYSTEM_PROMPT = """\
You are an expert prompt quality judge. Score the following prompt AND its output on 5 dimensions.
Return ONLY a valid JSON object with this exact schema:
{
  "clarity": <int 1-10>,
  "specificity": <int 1-10>,
  "context_completeness": <int 1-10>,
  "constraint_quality": <int 1-10>,
  "output_control": <int 1-10>,
  "reasoning": "<one-sentence rationale>"
}
Do not include any text outside this JSON object.
"""

JUDGE_USER_TEMPLATE = """\
Prompt:
\"\"\"
{prompt_text}
\"\"\"

LLM Output produced by this prompt:
\"\"\"
{output_text}
\"\"\"

Task context (what this prompt is used for):
{task_context}
"""


# ── Data-classes ─────────────────────────────────────────────────────────────
@dataclass
class DimensionScores:
    clarity: int = 5
    specificity: int = 5
    context_completeness: int = 5
    constraint_quality: int = 5
    output_control: int = 5
    reasoning: str = ""

    @property
    def total(self) -> float:
        return round(
            (
                self.clarity
                + self.specificity
                + self.context_completeness
                + self.constraint_quality
                + self.output_control
            )
            / 5,
            2,
        )


@dataclass
class EvalResult:
    """Fully typed, measured evaluation output consumed by workflow_roi.py."""
    # Outcomes (Primary Ground Truth)
    baseline_outcome: Optional[OutcomeEvalResult] = None
    optimized_outcome: Optional[OutcomeEvalResult] = None

    # Auxiliary Scores (Demoted from primary)
    baseline_scores: DimensionScores = field(default_factory=DimensionScores)
    optimized_scores: DimensionScores = field(default_factory=DimensionScores)

    # Deltas
    quality_delta: float = 0.0          # Computed from outcomes if available, else auxiliary scores
    cost_saved_usd: float = 0.0
    cost_saved_pct: float = 0.0
    latency_delta_ms: float = 0.0

    # Metadata
    evidence_class: str = "outcome_measured"    # upgraded from 'measured'
    judge_model: str = "unknown"
    judge_latency_ms: float = 0.0
    task_context: str = ""
    error: Optional[str] = None

    def to_measurement_method(self) -> dict[str, Any]:
        """Format accepted by workflow_roi.generate_roi_audit measurement_method field."""
        return {
            "cost": "actual_optimized_vs_estimated_direct_baseline_model",
            "quality": "real_business_outcome" if self.optimized_outcome else f"llm_judge_{self.judge_model}",
            "latency": "trace_observed_control_plane_overhead",
            "evidence_class": self.evidence_class,
            "judge_model": self.judge_model,
            "judge_latency_ms": self.judge_latency_ms,
        }

    def to_delta_patch(self) -> dict[str, Any]:
        """Patch dict to merge into the roi_audit delta block."""
        return {
            "quality_delta": round(self.quality_delta),
            "measured_quality_delta_float": round(self.quality_delta, 3),
            "cost_saved_usd": round(self.cost_saved_usd, 8),
            "cost_saved_pct": round(self.cost_saved_pct, 4),
            "latency_delta_ms": round(self.latency_delta_ms, 2),
            "evidence_class": self.evidence_class,
            "human_override_required": self.optimized_outcome.human_override_required if self.optimized_outcome else False,
            "is_successful": self.optimized_outcome.is_successful if self.optimized_outcome else False,
        }


# ── Core judge call ──────────────────────────────────────────────────────────
async def _call_judge(
    prompt_text: str,
    task_context: str,
    llm_service,
    model: str = "gpt-4o-mini",
    output_text: str = "",
) -> tuple[DimensionScores, float, str]:
    """
    Call the LLM judge for a prompt+output pair.
    Returns (DimensionScores, latency_ms, model_used).
    Falls back to heuristic zeros on any error.
    """
    if not llm_service or not prompt_text:
        return DimensionScores(), 0.0, "heuristic_fallback"

    user_msg = JUDGE_USER_TEMPLATE.format(
        prompt_text=prompt_text[:4000],   # hard cap to stay cheap
        output_text=(output_text or "(no output available)")[:4000],
        task_context=task_context or "general prompt optimization",
    )

    t0 = time.monotonic()
    try:
        # llm_service.chat() is the generic async chat entrypoint
        raw_response = await asyncio.wait_for(
            llm_service.chat(
                system_prompt=JUDGE_SYSTEM_PROMPT,
                user_message=user_msg,
                model=model,
                max_tokens=256,
                temperature=0.0,
            ),
            timeout=12.0,
        )
        latency_ms = (time.monotonic() - t0) * 1000

        # Parse JSON from response
        text = (raw_response or "").strip()
        # Find JSON object in response
        start = text.find("{")
        end = text.rfind("}") + 1
        if start >= 0 and end > start:
            text = text[start:end]

        parsed = json.loads(text)
        scores = DimensionScores(
            clarity=int(parsed.get("clarity", 5)),
            specificity=int(parsed.get("specificity", 5)),
            context_completeness=int(parsed.get("context_completeness", 5)),
            constraint_quality=int(parsed.get("constraint_quality", 5)),
            output_control=int(parsed.get("output_control", 5)),
            reasoning=str(parsed.get("reasoning", "")),
        )
        return scores, latency_ms, model

    except asyncio.TimeoutError:
        logger.warning("LLM judge timed out for model=%s", model)
        return DimensionScores(), (time.monotonic() - t0) * 1000, "timeout_heuristic"
    except Exception as exc:
        logger.warning("LLM judge error: %s", exc)
        return DimensionScores(), (time.monotonic() - t0) * 1000, "error_heuristic"


# ── Public pipeline entry-point ──────────────────────────────────────────────
async def run_measured_eval(
    baseline_prompt: str,
    optimized_prompt: str,
    baseline_cost_usd: float,
    optimized_cost_usd: float,
    task_context: str = "",
    llm_service=None,
    judge_model: str = "gpt-4o-mini",
    baseline_output: str = "",
    optimized_output: str = "",
    baseline_outcome: Optional[OutcomeEvalResult] = None,
    optimized_outcome: Optional[OutcomeEvalResult] = None,
) -> EvalResult:
    """
    Main entry-point. Evaluates both prompts utilizing real outcomes if available, 
    falling back to the auxiliary judge model concurrently, computes deltas,
    and returns an EvalResult with evidence_class="outcome_measured" or "measured".
    """
    if llm_service is None:
        try:
            from llm_service import get_llm_service
            llm_service = get_llm_service()
        except Exception:
            llm_service = None

    t0 = time.monotonic()

    # Run auxiliary judge on both prompts concurrently (now secondary signal)
    baseline_task = _call_judge(baseline_prompt, task_context, llm_service, judge_model, output_text=baseline_output)
    optimized_task = _call_judge(optimized_prompt, task_context, llm_service, judge_model, output_text=optimized_output)
    (baseline_scores, b_lat, b_model), (optimized_scores, o_lat, o_model) = await asyncio.gather(
        baseline_task, optimized_task
    )

    evidence_class = "outcome_measured" if (baseline_outcome and optimized_outcome) else "measured"
    error = None
    if evidence_class == "measured" and ("heuristic" in b_model or "heuristic" in o_model):
        evidence_class = "modeled"
        error = f"Auxiliary Judge fallback: baseline={b_model}, optimized={o_model}"

    # Quality delta computation
    # Ground Truth: If real business outcomes exist, use them primarily.
    if baseline_outcome and optimized_outcome:
        # e.g., 1.0 for success vs 0.0 for failure. If both succeed, delta is 0. 
        # If baseline failed (0.0) and optimized succeeded (1.0), delta is +1.0.
        quality_delta = float(optimized_outcome.is_successful) - float(baseline_outcome.is_successful)
        
        # We can also scale it to match the 1-10 heuristic range (e.g. +10, -10)
        quality_delta *= 10.0
    else:
        # Fallback to auxiliary judge total if no real outcome is provided
        quality_delta = optimized_scores.total - baseline_scores.total

    # Cost deltas
    cost_saved_usd = max(0.0, baseline_cost_usd - optimized_cost_usd)
    
    # If there is a human override, subtract the estimated cost of human intervention
    # (assuming $5.00 per human intervention as an example)
    if optimized_outcome and optimized_outcome.human_override_required:
        cost_saved_usd -= 5.0
    if baseline_outcome and baseline_outcome.human_override_required:
        cost_saved_usd += 5.0

    cost_saved_pct = (
        round((cost_saved_usd / baseline_cost_usd) * 100, 4)
        if baseline_cost_usd > 0
        else 0.0
    )

    judge_latency_ms = max(b_lat, o_lat)
    total_latency_ms = (time.monotonic() - t0) * 1000

    return EvalResult(
        baseline_outcome=baseline_outcome,
        optimized_outcome=optimized_outcome,
        baseline_scores=baseline_scores,
        optimized_scores=optimized_scores,
        quality_delta=quality_delta,
        cost_saved_usd=cost_saved_usd,
        cost_saved_pct=cost_saved_pct,
        latency_delta_ms=total_latency_ms,
        evidence_class=evidence_class,
        judge_model=b_model if "heuristic" not in b_model else judge_model,
        judge_latency_ms=judge_latency_ms,
        task_context=task_context,
        error=error,
    )


# ── Integration helper: patch an existing roi_audit dict ────────────────────
async def enrich_roi_audit_with_measured_eval(
    roi_audit: dict[str, Any],
    baseline_prompt: str,
    optimized_prompt: str,
    task_context: str = "",
    llm_service=None,
    baseline_output: str = "",
    optimized_output: str = "",
    baseline_outcome: Optional[OutcomeEvalResult] = None,
    optimized_outcome: Optional[OutcomeEvalResult] = None,
) -> dict[str, Any]:
    """
    Convenience wrapper: takes an existing roi_audit dict produced by
    workflow_roi.generate_roi_audit() and upgrades its delta + measurement_method
    blocks with measured LLM-judge scores and real business outcomes.

    Mutates roi_audit in-place and returns it.
    Safe to call; on any error the original dict is returned unchanged.
    """
    try:
        baseline_cost = float((roi_audit.get("baseline") or {}).get("estimated_cost_usd", 0.0))
        optimized_cost = float((roi_audit.get("optimized") or {}).get("actual_cost_usd", 0.0))

        result = await run_measured_eval(
            baseline_prompt=baseline_prompt,
            optimized_prompt=optimized_prompt,
            baseline_cost_usd=baseline_cost,
            optimized_cost_usd=optimized_cost,
            task_context=task_context,
            llm_service=llm_service,
            baseline_output=baseline_output,
            optimized_output=optimized_output,
            baseline_outcome=baseline_outcome,
            optimized_outcome=optimized_outcome,
        )

        # Patch delta block
        delta = roi_audit.get("delta") or {}
        delta.update(result.to_delta_patch())
        roi_audit["delta"] = delta

        # Upgrade measurement_method to measured
        roi_audit["measurement_method"] = result.to_measurement_method()

        # Attach real business outcomes if they exist
        if result.baseline_outcome or result.optimized_outcome:
            roi_audit["business_outcomes"] = {
                "baseline": result.baseline_outcome.to_dict() if result.baseline_outcome else None,
                "optimized": result.optimized_outcome.to_dict() if result.optimized_outcome else None,
            }

        # Attach full auxiliary scores for observability
        roi_audit["auxiliary_llm_judge"] = {
            "baseline": asdict(result.baseline_scores),
            "optimized": asdict(result.optimized_scores),
            "error": result.error,
        }
        # Backward-compatible alias for older readers and tests.
        roi_audit["llm_judge"] = roi_audit["auxiliary_llm_judge"]

        logger.info(
            "Measured eval complete: evidence_class=%s quality_delta=%.2f cost_saved=%.6f",
            result.evidence_class,
            result.quality_delta,
            result.cost_saved_usd,
        )

    except Exception as exc:
        logger.warning("enrich_roi_audit_with_measured_eval failed: %s", exc)

    return roi_audit
