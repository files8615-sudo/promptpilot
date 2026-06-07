import pytest

from domain.models import PromptRequest
from services.trust_assurance import build_trust_assurance


def _roi_audit(*, quality_delta=0.0, cost_saved_usd=0.0025, overhead_ms=90.0, fallback=False):
    return {
        "workflow_profile": {"id": "support_automation", "name": "Support Automation"},
        "deployment_mode": "optimized",
        "baseline": {"estimated_cost_usd": 0.0100, "model": "gpt-5.2"},
        "optimized": {"actual_cost_usd": 0.0075, "model": "llama-3.1-8b-instant"},
        "delta": {
            "cost_saved_usd": cost_saved_usd,
            "quality_delta": quality_delta,
            "control_plane_overhead_ms": overhead_ms,
        },
        "trust_signals": {
            "trace_id": "trace-current",
            "proof_status": "strong" if cost_saved_usd > 0 and quality_delta >= 0 else "watch_quality",
            "fallback_triggered": fallback,
        },
        "aha_moment": "Optimized route preserved quality while reducing cost on the measured workflow.",
    }


def _history_item(*, quality_delta=0.5, cost_saved_usd=0.0025, overhead_ms=90.0, fallback=False):
    return {
        "roi_audit": {
            "delta": {
                "cost_saved_usd": cost_saved_usd,
                "quality_delta": quality_delta,
                "control_plane_overhead_ms": overhead_ms,
            },
            "trust_signals": {
                "fallback_triggered": fallback,
            },
        }
    }


@pytest.mark.asyncio
async def test_trust_assurance_marks_small_synthetic_samples_low_confidence(monkeypatch):
    async def _history(*args, **kwargs):
        return [_history_item() for _ in range(3)]

    monkeypatch.setattr("services.trust_assurance._load_recent_workflow_traces", _history)

    request = PromptRequest(
        raw_prompt="Draft a support response for a refund request.",
        workflow_profile="support_automation",
        traffic_type="synthetic",
        deployment_mode="optimized",
    )

    trust = await build_trust_assurance(
        prompt_request=request,
        roi_audit=_roi_audit(),
        user_id="demo-user",
        org_id=101,
    )

    assert trust["confidence"]["confidence"] == "low"
    assert trust["confidence"]["based_on"] == "synthetic"
    assert trust["deployment"]["deploy_recommendation"] == "do_not_enable"
    assert trust["deployment"]["risk_level"] == "high"


@pytest.mark.asyncio
async def test_trust_assurance_enables_real_stable_high_volume_runs(monkeypatch):
    async def _history(*args, **kwargs):
        return [_history_item(quality_delta=0.6, cost_saved_usd=0.0024, overhead_ms=95.0) for _ in range(1000)]

    monkeypatch.setattr("services.trust_assurance._load_recent_workflow_traces", _history)

    request = PromptRequest(
        raw_prompt="Generate a support reply with refund steps.",
        workflow_profile="support_automation",
        traffic_type="real",
        deployment_mode="optimized",
    )

    trust = await build_trust_assurance(
        prompt_request=request,
        roi_audit=_roi_audit(quality_delta=0.7, cost_saved_usd=0.0026, overhead_ms=96.0),
        user_id="demo-user",
        org_id=101,
    )

    assert trust["confidence"]["confidence"] == "medium"
    assert trust["confidence"]["sample_size"] == 1001
    assert trust["confidence"]["stability"] == "stable"
    assert trust["confidence"]["evidence_class"] == "modeled"
    assert trust["deployment"]["deploy_recommendation"] == "cautious_enable"
    assert trust["result"] == "ready_for_guarded_rollout"


@pytest.mark.asyncio
async def test_trust_assurance_rolls_back_on_quality_regression(monkeypatch):
    async def _history(*args, **kwargs):
        return [_history_item(quality_delta=1.5, cost_saved_usd=0.0020, overhead_ms=80.0, fallback=False) for _ in range(40)]

    monkeypatch.setattr("services.trust_assurance._load_recent_workflow_traces", _history)

    request = PromptRequest(
        raw_prompt="Review a policy-sensitive support response.",
        workflow_profile="support_automation",
        traffic_type="real",
        deployment_mode="optimized",
    )

    trust = await build_trust_assurance(
        prompt_request=request,
        roi_audit=_roi_audit(quality_delta=-2.5, cost_saved_usd=0.0008, overhead_ms=700.0, fallback=True),
        user_id="demo-user",
        org_id=101,
    )

    assert trust["regression"]["regression_detected"] is True
    assert trust["regression"]["severity"] == "high"
    assert trust["regression"]["recommended_action"] == "rollback"
    assert trust["deployment"]["deploy_recommendation"] == "do_not_enable"
    assert trust["report"]["recommendation"] == "[Modeled ROI] This workflow should not be enabled in production yet."

def test_evaluate_shadow_gate_significant_improvement():
    from services.workflow_roi import evaluate_shadow_gate
    stable = {"mean_score": 0.5, "variance": 0.01, "alpha": 50, "beta": 50}
    candidate = {"mean_score": 0.8, "variance": 0.01, "alpha": 80, "beta": 20}
    result = evaluate_shadow_gate(stable, candidate, 0.01, 0.01)
    assert result["statistically_proven"] is True
    assert result["deployment_recommendation"] == "PROCEED"

def test_evaluate_shadow_gate_matches_quality_lower_cost():
    from services.workflow_roi import evaluate_shadow_gate
    stable = {"mean_score": 0.8, "variance": 0.01, "alpha": 80, "beta": 20}
    candidate = {"mean_score": 0.81, "variance": 0.01, "alpha": 81, "beta": 19}
    result = evaluate_shadow_gate(stable, candidate, 0.01, 0.0075) # 25% cost reduction
    assert result["statistically_proven"] is True
    assert result["deployment_recommendation"] == "PROCEED"

def test_evaluate_shadow_gate_hold():
    from services.workflow_roi import evaluate_shadow_gate
    stable = {"mean_score": 0.8, "variance": 0.01, "alpha": 80, "beta": 20}
    candidate = {"mean_score": 0.8, "variance": 0.01, "alpha": 80, "beta": 20}
    result = evaluate_shadow_gate(stable, candidate, 0.01, 0.009) # 10% cost reduction, no sig improvement
    assert result["statistically_proven"] is False
    assert result["deployment_recommendation"] == "HOLD"
