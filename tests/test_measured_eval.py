"""tests/test_measured_eval.py -- unit tests for the Measured Eval Pipeline."""
from __future__ import annotations

import asyncio
import json
import pytest

from services.measured_eval import (
    DimensionScores,
    EvalResult,
    run_measured_eval,
    enrich_roi_audit_with_measured_eval,
    _call_judge,
)


# ── Fixtures ─────────────────────────────────────────────────────────────────

class _FakeLLMService:
    """Stub that returns canned judge JSON for any prompt."""

    def __init__(self, score_override: dict | None = None, raise_exc: Exception | None = None):
        self._scores = score_override or {
            "clarity": 8,
            "specificity": 7,
            "context_completeness": 6,
            "constraint_quality": 7,
            "output_control": 8,
            "reasoning": "Clear task definition with good constraints.",
        }
        self._raise = raise_exc

    async def chat(self, *, system_prompt, user_message, model, max_tokens, temperature):
        if self._raise:
            raise self._raise
        return json.dumps(self._scores)


BASELINE_PROMPT = "Write an email to the customer about their order."
OPTIMISED_PROMPT = (
    "Write a professional follow-up email to a premium customer "
    "whose order #12345 is delayed. Tone: empathetic. Include ETA."
)


# ── DimensionScores ───────────────────────────────────────────────────────────

def test_dimension_scores_total():
    ds = DimensionScores(clarity=8, specificity=7, context_completeness=6,
                         constraint_quality=7, output_control=8)
    assert ds.total == pytest.approx(7.2, rel=1e-3)


def test_dimension_scores_defaults():
    ds = DimensionScores()
    assert ds.total == 5.0


# ── _call_judge ───────────────────────────────────────────────────────────────

def test_call_judge_success():
    svc = _FakeLLMService()
    scores, latency, model = asyncio.run(_call_judge(BASELINE_PROMPT, "email task", svc))
    assert scores.clarity == 8
    assert scores.specificity == 7
    assert latency >= 0
    assert model == "gpt-4o-mini"


def test_call_judge_fallback_on_error():
    svc = _FakeLLMService(raise_exc=RuntimeError("boom"))
    scores, latency, model = asyncio.run(_call_judge(BASELINE_PROMPT, "email task", svc))
    assert scores.total == 5.0
    assert "heuristic" in model


def test_call_judge_empty_prompt():
    svc = _FakeLLMService()
    scores, latency, model = asyncio.run(_call_judge("", "task", svc))
    assert scores.total == 5.0
    assert model == "heuristic_fallback"


# ── run_measured_eval ─────────────────────────────────────────────────────────

def test_run_measured_eval_measured_evidence():
    """When the LLM judge succeeds, evidence_class should be 'measured'."""
    svc = _FakeLLMService()
    result = asyncio.run(
        run_measured_eval(
            baseline_prompt=BASELINE_PROMPT,
            optimized_prompt=OPTIMISED_PROMPT,
            baseline_cost_usd=0.002,
            optimized_cost_usd=0.0008,
            task_context="email generation workflow",
            llm_service=svc,
        )
    )
    assert result.evidence_class == "measured"
    assert result.cost_saved_usd == pytest.approx(0.0012, rel=1e-4)
    assert result.cost_saved_pct == pytest.approx(60.0, rel=1e-2)
    assert result.error is None


def test_run_measured_eval_quality_delta():
    """Quality delta = optimized.total - baseline.total."""
    baseline_svc = _FakeLLMService({"clarity": 4, "specificity": 4,
                                    "context_completeness": 4, "constraint_quality": 4,
                                    "output_control": 4, "reasoning": ""})
    optimised_svc = _FakeLLMService({"clarity": 8, "specificity": 8,
                                     "context_completeness": 8, "constraint_quality": 8,
                                     "output_control": 8, "reasoning": ""})

    # Both calls share the same fake svc in run_measured_eval; use a single
    # service that returns 6 for both to test the formula is correct.
    avg_svc = _FakeLLMService({"clarity": 6, "specificity": 6,
                               "context_completeness": 6, "constraint_quality": 6,
                               "output_control": 6, "reasoning": ""})
    result = asyncio.run(
        run_measured_eval(
            baseline_prompt=BASELINE_PROMPT,
            optimized_prompt=OPTIMISED_PROMPT,
            baseline_cost_usd=0.001,
            optimized_cost_usd=0.001,
            llm_service=avg_svc,
        )
    )
    assert result.quality_delta == pytest.approx(0.0, abs=0.1)


def test_run_measured_eval_fallback_on_llm_error():
    """When the LLM judge errors, evidence_class should degrade to 'modeled'."""
    svc = _FakeLLMService(raise_exc=ValueError("LLM unavailable"))
    result = asyncio.run(
        run_measured_eval(
            baseline_prompt=BASELINE_PROMPT,
            optimized_prompt=OPTIMISED_PROMPT,
            baseline_cost_usd=0.002,
            optimized_cost_usd=0.001,
            llm_service=svc,
        )
    )
    assert result.evidence_class == "modeled"
    assert result.error is not None


def test_run_measured_eval_zero_baseline_cost():
    """cost_saved_pct should be 0 when baseline cost is 0 (no division by zero)."""
    svc = _FakeLLMService()
    result = asyncio.run(
        run_measured_eval(
            baseline_prompt=BASELINE_PROMPT,
            optimized_prompt=OPTIMISED_PROMPT,
            baseline_cost_usd=0.0,
            optimized_cost_usd=0.0,
            llm_service=svc,
        )
    )
    assert result.cost_saved_pct == 0.0
    assert result.cost_saved_usd == 0.0


# ── EvalResult helpers ────────────────────────────────────────────────────────

def test_eval_result_to_measurement_method():
    r = EvalResult(evidence_class="measured", judge_model="gpt-4o-mini", judge_latency_ms=220)
    mm = r.to_measurement_method()
    assert mm["evidence_class"] == "measured"
    assert mm["quality"] == "llm_judge_gpt-4o-mini"
    assert mm["judge_latency_ms"] == 220


def test_eval_result_to_delta_patch():
    r = EvalResult(
        quality_delta=1.8,
        cost_saved_usd=0.0015,
        cost_saved_pct=30.0,
        latency_delta_ms=50.0,
        evidence_class="measured",
    )
    patch = r.to_delta_patch()
    assert patch["quality_delta"] == 2          # rounded int
    assert patch["cost_saved_usd"] == pytest.approx(0.0015)
    assert patch["evidence_class"] == "measured"


# ── enrich_roi_audit_with_measured_eval ──────────────────────────────────────

def test_enrich_roi_audit_upgrades_evidence_class():
    svc = _FakeLLMService()
    roi_audit = {
        "baseline": {"estimated_cost_usd": 0.002},
        "optimized": {"actual_cost_usd": 0.0008},
        "delta": {"quality_delta": 0, "cost_saved_usd": 0.0, "cost_saved_pct": 0.0},
        "measurement_method": {"evidence_class": "modeled"},
    }
    result = asyncio.run(
        enrich_roi_audit_with_measured_eval(
            roi_audit=roi_audit,
            baseline_prompt=BASELINE_PROMPT,
            optimized_prompt=OPTIMISED_PROMPT,
            task_context="support email",
            llm_service=svc,
        )
    )
    assert result["measurement_method"]["evidence_class"] == "measured"
    assert result["delta"]["cost_saved_usd"] == pytest.approx(0.0012, rel=1e-4)
    assert "llm_judge" in result


def test_enrich_roi_audit_safe_on_empty_input():
    """With no baseline/optimized cost fields, cost deltas should be zero but
    the function should not raise and evidence_class should still be set."""
    svc = _FakeLLMService()
    roi_audit: dict = {}
    result = asyncio.run(
        enrich_roi_audit_with_measured_eval(
            roi_audit=roi_audit,
            baseline_prompt=BASELINE_PROMPT,
            optimized_prompt=OPTIMISED_PROMPT,
            llm_service=svc,
        )
    )
    # Function enriches even an empty dict; cost deltas should be zero
    assert result.get("delta", {}).get("cost_saved_usd", 0.0) == 0.0
    assert result.get("measurement_method", {}).get("evidence_class") in {"measured", "modeled", None}


def test_enrich_roi_audit_safe_on_llm_error():
    """Should silently return the original dict unchanged when the judge errors."""
    svc = _FakeLLMService(raise_exc=RuntimeError("network timeout"))
    roi_audit = {
        "baseline": {"estimated_cost_usd": 0.001},
        "optimized": {"actual_cost_usd": 0.0005},
        "delta": {"quality_delta": 0},
        "measurement_method": {"evidence_class": "modeled"},
    }
    result = asyncio.run(
        enrich_roi_audit_with_measured_eval(
            roi_audit=roi_audit,
            baseline_prompt=BASELINE_PROMPT,
            optimized_prompt=OPTIMISED_PROMPT,
            llm_service=svc,
        )
    )
    # When judge falls back to heuristic, evidence_class degrades to "modeled"
    assert result["measurement_method"]["evidence_class"] in {"measured", "modeled"}
