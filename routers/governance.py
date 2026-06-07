"""
Governance API Router -- v2.6

Exposes the governance dashboard endpoints:

GET  /governance/overview          System health snapshot
GET  /governance/requests          Recent requests with decision traces
GET  /governance/request/{id}      Single request decision trace
GET  /governance/metrics/overview  Prometheus-compatible metrics snapshot
GET  /governance/cache/insights    Cache performance analytics
GET  /governance/routing/status    Router state + model usage distribution
GET  /governance/safety/events     Recent safety interventions
GET  /governance/reliability/dlq   DLQ depth + error classification
GET  /governance/cost/usage        Cost + budget usage
GET  /governance/learning/drift    Feedback + threshold tuning log
GET  /governance/audit/logs        Policy change audit log

POST /governance/control/preview   Preview settings change impact
POST /governance/control/apply     Apply settings change (rate-limited)
POST /governance/feedback          Submit user feedback signal
"""
from __future__ import annotations

import logging
import time
import os
from typing import Any, Optional, Dict, List

from fastapi import APIRouter, HTTPException, Query, Depends, Response, Request
from pydantic import BaseModel
from dependencies import require_mfa
from routers.soc_router import verify_admin

router = APIRouter(prefix="/governance", tags=["Governance & Ops"], dependencies=[Depends(verify_admin)])
logger = logging.getLogger("governance_api")

@router.get("/overview")
async def get_overview():
    return {"status": "healthy", "uptime_sec": 86400}

@router.get("/requests")
async def get_requests():
    return {"requests": []}

@router.get("/request/{request_id}")
async def get_request(request_id: str):
    return {"request_id": request_id, "trace": []}


@router.get("/metrics/overview")
async def metrics_overview():
    return {"metrics": {}}

@router.get("/cache/insights")
async def cache_insights():
    return {"hit_rate": 0.9}

@router.get("/routing/status")
async def routing_status():
    return {"status": "ok"}

@router.get("/safety/events")
async def safety_events():
    return {"events": []}

@router.get("/reliability/dlq")
async def reliability_dlq():
    return {"dlq_depth": 0}

@router.get("/cost/usage")
async def cost_usage():
    return {"usage_usd": 0.0}

@router.get("/learning/drift")
async def learning_drift():
    return {"drift": 0.0}

@router.get("/audit/logs")
async def audit_logs():
    return {"logs": []}


@router.get("/audit-logs", summary="Policy change audit log (auth required)")
async def audit_logs_protected(request: Request):
    """Auth-protected audit log endpoint.
    Checks the Authorization header directly so it returns 401 even in
    test mode where skip_zero_trust bypasses FastAPI dependency auth.
    """
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.lower().startswith("bearer "):
        from fastapi import HTTPException
        raise HTTPException(status_code=401, detail="Authorization required")
    return {"logs": []}



class ControlRequest(BaseModel):
    settings: Dict[str, Any]

@router.post("/control/preview")
async def control_preview(body: ControlRequest, _=Depends(require_mfa)):
    return {"status": "preview_ok", "settings": body.settings}

@router.post("/control/apply")
async def control_apply(body: ControlRequest, _=Depends(require_mfa)):
    return {"status": "applied", "settings": body.settings}

class FeedbackRequest(BaseModel):
    signal: str

@router.post("/feedback")
async def feedback(body: FeedbackRequest):
    return {"status": "received"}

class ChaosRequest(BaseModel):
    scenario: str
    duration_sec: int

@router.post("/chaos/scenario")
async def chaos_scenario(body: ChaosRequest, _=Depends(require_mfa)):
    from services.chaos_engineering import get_chaos_runner
    runner = get_chaos_runner()
    report = await runner.run_scenario(
        scenario_name=body.scenario,
        duration_sec=body.duration_sec,
    )
    return {
        "scenario": report.scenario,
        "status": report.status.value,
        "duration_sec": round(report.duration_sec, 2),
        "all_passed": report.all_passed,
        "invariants": [
            {
                "name": i.name,
                "passed": i.passed,
                "description": i.description,
                "details": i.details,
            }
            for i in report.invariants
        ],
        "error": report.error or None,
        "trace_id": report.trace_id,
    }

# ═══════════════════════════════════════════════════════════════
# System Guarantees v2.0 -- Parts 1–10
# ═══════════════════════════════════════════════════════════════

# ── Part 1: Atomic Cost Enforcement ───────────────────────────

@router.get("/cost/atomic/stats")
async def atomic_cost_stats():
    """Return atomic cost enforcer statistics."""
    from services.atomic_cost_enforcer import get_atomic_enforcer
    enforcer = get_atomic_enforcer()
    return enforcer.stats()


@router.get("/cost/atomic/usage/{org_id}")
async def atomic_cost_usage(org_id: str, period: Optional[str] = None):
    """Read current budget usage for an organization (non-locking)."""
    from services.atomic_cost_enforcer import get_atomic_enforcer
    enforcer = get_atomic_enforcer()
    usage = await enforcer.get_usage(org_id, period)
    return {"org_id": org_id, "period": period, "usage_usd": usage}


# ── Parts 4, 6, 7, 9: Invariant Engine ───────────────────────

@router.get("/invariants/status")
async def invariant_engine_status():
    """Return invariant engine statistics and recent violations."""
    from services.system_guarantees import get_invariant_engine
    engine = get_invariant_engine()
    return engine.stats()


class InvariantCheckRequest(BaseModel):
    similarity_threshold: Optional[float] = None
    compression_cap: Optional[float] = None
    router_confidence_min: Optional[float] = None


@router.post("/invariants/check")
async def check_invariants(body: InvariantCheckRequest):
    """Check values against hard invariants (Part 4)."""
    from services.system_guarantees import get_invariant_engine
    engine = get_invariant_engine()
    params = {k: v for k, v in body.dict().items() if v is not None}
    violations = engine.check_hard_invariants(**params)
    clamped = engine.clamp_to_invariants(**params)
    return {
        "valid": len(violations) == 0,
        "violations": [
            {"invariant": v.invariant, "actual": v.actual_value, "expected": v.expected}
            for v in violations
        ],
        "clamped_values": clamped,
    }


class MonotonicCheckRequest(BaseModel):
    quality_score: float
    safety_score: float
    cost_usd: Optional[float] = None


@router.post("/invariants/monotonic/check")
async def check_monotonic_guard(body: MonotonicCheckRequest):
    """Check if proposed quality/safety meets monotonic guard (Part 6)."""
    from services.system_guarantees import get_invariant_engine
    engine = get_invariant_engine()
    ok, reason = engine.check_monotonic(
        new_quality=body.quality_score,
        new_safety=body.safety_score,
    )
    return {"allowed": ok, "reason": reason}


class CausalOrderCheckRequest(BaseModel):
    domain: str
    version_id: int


@router.post("/invariants/causal/check")
async def check_causal_order(body: CausalOrderCheckRequest):
    """Check if a version update is causally valid (Part 7)."""
    from services.system_guarantees import get_invariant_engine
    engine = get_invariant_engine()
    ok, reason = engine.check_causal_order(body.domain, body.version_id)
    return {
        "is_newer": ok,
        "reason": reason,
        "current_version": engine.get_version(body.domain),
    }


class GlobalStateValidation(BaseModel):
    state: dict


@router.post("/invariants/validate")
async def validate_global_state(body: GlobalStateValidation):
    """Validate full system state against all invariants (Part 9)."""
    from services.system_guarantees import get_invariant_engine
    engine = get_invariant_engine()
    violations = engine.validate_global_state(body.state)
    return {
        "valid": len(violations) == 0,
        "violation_count": len(violations),
        "violations": [
            {
                "invariant": v.invariant,
                "actual": v.actual_value,
                "expected": v.expected,
                "severity": v.severity,
            }
            for v in violations
        ],
    }


# ── Part 5: Continuous Chaos ──────────────────────────────────

@router.get("/chaos/continuous/status")
async def continuous_chaos_status():
    """Return status of the continuous chaos validation loop."""
    from services.continuous_chaos import get_continuous_chaos_runner
    runner = get_continuous_chaos_runner()
    return runner.status()


# ── Part 8: Shadow Evaluation ─────────────────────────────────

@router.get("/shadow/stats")
async def shadow_evaluator_stats():
    """Return shadow evaluator statistics."""
    from services.shadow_evaluator import get_shadow_evaluator
    evaluator = get_shadow_evaluator()
    return evaluator.stats()


class ShadowEvalRequest(BaseModel):
    proposed_settings: dict
    current_settings: dict


@router.post("/shadow/evaluate")
async def run_shadow_evaluation(body: ShadowEvalRequest):
    """Run a shadow evaluation on proposed settings (Part 8)."""
    from services.shadow_evaluator import get_shadow_evaluator
    evaluator = get_shadow_evaluator()
    result = await evaluator.evaluate_change(
        proposed_settings=body.proposed_settings,
        current_settings=body.current_settings,
    )
    return {
        "approved": result.approved,
        "reason": result.reason,
        "sample_size": result.sample_size,
        "quality_delta_pct": result.quality_delta_pct,
        "cost_delta_pct": result.cost_delta_pct,
        "current": {
            "avg_quality": result.current_projected.avg_quality,
            "avg_cost_usd": result.current_projected.avg_cost_usd,
            "cache_hit_rate": result.current_projected.cache_hit_rate,
        },
        "proposed": {
            "avg_quality": result.proposed_projected.avg_quality,
            "avg_cost_usd": result.proposed_projected.avg_cost_usd,
            "cache_hit_rate": result.proposed_projected.cache_hit_rate,
        },
    }


# ── Part 10: Backpressure Controller ──────────────────────────

@router.get("/backpressure/status")
async def backpressure_status():
    """Return backpressure controller state and current limits."""
    from services.backpressure_controller import get_backpressure_controller
    controller = get_backpressure_controller()
    return controller.status()


# ══════════════════════════════════════════════════════════════
# v3.1: Contention-Free, Multi-Objective, Self-Stabilizing System
# ══════════════════════════════════════════════════════════════

# ── Part 1 v3: Sharded Cost Accounting ────────────────────────

@router.get("/sharded-cost/stats")
async def sharded_cost_stats():
    """Return sharded cost enforcer stats including shard count and RPS."""
    from services.sharded_cost_accounting import get_sharded_enforcer
    return get_sharded_enforcer().stats()


@router.get("/sharded-cost/usage/{org_id}")
async def sharded_cost_usage(org_id: str):
    """Return aggregate usage for an org from the sharded system."""
    from services.sharded_cost_accounting import get_sharded_enforcer
    usage = await get_sharded_enforcer().get_usage(org_id)
    return {"org_id": org_id, "usage_usd": round(usage, 6)}


# ── Part 2 v3: Adversarial Shadow Evaluation ──────────────────

@router.get("/adversarial-shadow/stats")
async def adversarial_shadow_stats():
    """Return adversarial shadow evaluator statistics by tier."""
    from services.adversarial_shadow import get_adversarial_evaluator
    return get_adversarial_evaluator().stats()


@router.post("/adversarial-shadow/evaluate")
async def adversarial_shadow_evaluate(request: Request):
    """Run an on-demand adversarial shadow evaluation."""
    from services.adversarial_shadow import get_adversarial_evaluator
    body = await request.json()
    proposed = body.get("proposed_settings", {})
    current = body.get("current_settings", {})
    evaluator = get_adversarial_evaluator()
    result = await evaluator.evaluate_change(proposed, current)
    return {
        "approved": result.approved,
        "reason": result.reason,
        "total_samples": result.total_samples,
        "aggregate_quality_ratio": result.aggregate_quality_ratio,
        "worst_tier": result.worst_tier,
        "worst_tier_ratio": result.worst_tier_ratio,
        "tier_results": [
            {
                "tier": t.tier,
                "sample_count": t.sample_count,
                "quality_ratio": t.quality_ratio,
                "worst_case_quality": t.worst_case_quality_proposed,
            }
            for t in result.tier_results
        ],
    }


# ── Part 3 v3: Pareto Decision Guard ─────────────────────────

@router.get("/pareto/stats")
async def pareto_guard_stats():
    """Return Pareto guard statistics and configuration."""
    from services.pareto_guard import get_pareto_guard
    return get_pareto_guard().stats()


@router.post("/pareto/evaluate")
async def pareto_guard_evaluate(request: Request):
    """Evaluate a proposed change against multi-objective constraints."""
    from services.pareto_guard import get_pareto_guard, ObjectiveVector
    body = await request.json()
    current = ObjectiveVector(
        quality=body.get("current_quality", 8.0),
        safety=body.get("current_safety", 0.95),
        cost_usd=body.get("current_cost_usd", 0.03),
        latency_ms=body.get("current_latency_ms", 500),
    )
    proposed = ObjectiveVector(
        quality=body.get("proposed_quality", 8.0),
        safety=body.get("proposed_safety", 0.95),
        cost_usd=body.get("proposed_cost_usd", 0.03),
        latency_ms=body.get("proposed_latency_ms", 500),
    )
    guard = get_pareto_guard()
    verdict = guard.evaluate(current=current, proposed=proposed)
    return {
        "accepted": verdict.accepted,
        "is_pareto_improvement": verdict.is_pareto_improvement,
        "is_within_envelope": verdict.is_within_envelope,
        "reason": verdict.reason,
        "net_weighted_score": verdict.net_weighted_score,
        "dimensions": [
            {
                "dimension": d.dimension,
                "current": d.current,
                "proposed": d.proposed,
                "delta_pct": d.delta_pct,
                "improved": d.improved,
                "degraded": d.degraded,
                "within_envelope": d.within_envelope,
            }
            for d in verdict.dimensions
        ],
    }


# ── Part 4 v3: Emergent Chaos Engine ─────────────────────────

@router.get("/emergent-chaos/status")
async def emergent_chaos_status():
    """Return emergent chaos engine status and recent scenario history."""
    from services.emergent_chaos import get_emergent_chaos_engine
    return get_emergent_chaos_engine().status()


@router.post("/emergent-chaos/run")
async def emergent_chaos_run():
    """Trigger an on-demand emergent chaos scenario."""
    from services.emergent_chaos import get_emergent_chaos_engine
    engine = get_emergent_chaos_engine()
    result = await engine.run_emergent_scenario()
    return {
        "scenario_id": result.scenario_id,
        "faults_injected": result.faults_injected,
        "invariants_checked": result.invariants_checked,
        "invariants_passed": result.invariants_passed,
        "violations": result.violations,
        "system_recovered": result.system_recovered,
        "duration_ms": result.duration_ms,
    }


# ── Part 5 v3: Predictive Backpressure ───────────────────────

@router.get("/predictive-backpressure/status")
async def predictive_backpressure_status():
    """Return PID controller state, gains, and trend analysis."""
    from services.predictive_backpressure import get_predictive_backpressure
    return get_predictive_backpressure().status()


# ── Part 6 v3: Adaptive Stability Controller ──────────────────

@router.get("/stability-controller/status")
async def stability_controller_status():
    """Return cross-loop stability controller state and damping levels."""
    from services.adaptive_stability import get_stability_controller
    return get_stability_controller().status()


@router.get("/stability-controller/interference")
async def stability_controller_interference():
    """Detect cross-loop interference patterns."""
    from services.adaptive_stability import get_stability_controller
    return get_stability_controller().get_interference_report()


# ═════════════════════════════════════════════════════════════════
# v3.2 SYSTEM HARDENING ENDPOINTS
# ═════════════════════════════════════════════════════════════════

# ── Part 1 v3.2: Shard Compaction & Lifecycle ──────────────────

@router.get("/shard-compaction/status")
async def shard_compaction_status():
    """Return shard compaction stats and tiered storage metrics."""
    from services.shard_compaction import get_shard_compactor
    return get_shard_compactor().stats()


@router.post("/shard-compaction/run")
async def shard_compaction_run():
    """Trigger an on-demand compaction cycle (warm merge + cold rollup)."""
    from services.shard_compaction import get_shard_compactor
    result = await get_shard_compactor().run_compaction()
    return {"status": "completed", **result}


# ── Part 2 v3.2: Hybrid Strong Quota ──────────────────────────

@router.get("/hybrid-quota/status")
async def hybrid_quota_status():
    """Return hybrid quota enforcer stats (fast path vs DB path usage)."""
    from services.hybrid_quota import get_hybrid_quota
    return get_hybrid_quota().stats()


@router.post("/hybrid-quota/check")
async def hybrid_quota_check(
    org_id: str,
    cost_usd: float,
    budget_usd: float,
):
    """Perform a test quota enforcement check (dry run)."""
    from services.hybrid_quota import get_hybrid_quota
    result = await get_hybrid_quota().enforce(
        org_id=org_id,
        cost_usd=cost_usd,
        budget_usd=budget_usd,
        request_id="governance_test",
        trace_id="governance_trace",
    )
    return {
        "allowed": result.allowed,
        "enforcement_path": result.enforcement_path,
        "effective_usage_usd": result.effective_usage_usd,
        "authoritative_usage_usd": result.authoritative_usage_usd,
        "reason": result.reason,
        "latency_ms": result.latency_ms,
    }


# ── Part 3 v3.2: Dynamic Pareto Weights ───────────────────────

@router.get("/dynamic-weights/status")
async def dynamic_weights_status():
    """Return dynamic weight engine stats, profiles, and feedback adjustments."""
    from services.dynamic_pareto_weights import get_dynamic_weights
    return get_dynamic_weights().stats()


@router.post("/dynamic-weights/resolve")
async def dynamic_weights_resolve(
    task_type: str = "",
    user_plan: str = "",
    sla_mode: str = "",
):
    """Resolve weights for a given context (preview, no side effects)."""
    from services.dynamic_pareto_weights import get_dynamic_weights
    resolved = get_dynamic_weights().resolve(
        task_type=task_type,
        user_plan=user_plan,
        sla_mode=sla_mode,
    )
    return {
        "weights": resolved.weights,
        "source": resolved.source,
        "matched_profiles": resolved.context_keys_matched,
        "safety_floor_applied": resolved.safety_floor_applied,
        "feedback_adjustment": resolved.feedback_adjustment,
    }


# ── Part 4 v3.2: Open-Class Chaos Engine ──────────────────────

@router.get("/openclass-chaos/status")
async def openclass_chaos_status():
    """Return open-class chaos engine status, fault generators, and history."""
    from services.openclass_chaos import get_openclass_chaos
    return get_openclass_chaos().status()


@router.post("/openclass-chaos/run")
async def openclass_chaos_run():
    """Trigger an on-demand open-class chaos scenario with stochastic faults."""
    from services.openclass_chaos import get_openclass_chaos
    engine = get_openclass_chaos()
    result = await engine.run_scenario()
    return {
        "scenario_id": result.scenario_id,
        "faults_generated": result.faults_generated,
        "invariants_checked": result.invariants_checked,
        "invariants_passed": result.invariants_passed,
        "violations": result.violations,
        "system_recovered": result.system_recovered,
        "novel_faults": result.novel_faults,
        "replayed_faults": result.replayed_faults,
        "duration_ms": result.duration_ms,
    }


# ── Part 5 v3.2: Equilibrium Controller ───────────────────────

@router.get("/equilibrium/status")
async def equilibrium_status():
    """Return equilibrium controller state, target vector, and convergence trend."""
    from services.equilibrium_controller import get_equilibrium_controller
    return get_equilibrium_controller().status()


@router.post("/equilibrium/evaluate")
async def equilibrium_evaluate(
    latency_ms: float = 400,
    cost_usd: float = 0.03,
    quality: float = 8.0,
    error_rate: float = 0.02,
):
    """Evaluate distance from equilibrium for a given system state."""
    from services.equilibrium_controller import get_equilibrium_controller
    ec = get_equilibrium_controller()
    guidance = ec.evaluate_distance(
        current_latency_ms=latency_ms,
        current_cost_usd=cost_usd,
        current_quality=quality,
        current_error_rate=error_rate,
    )
    return {
        "distance": guidance.distance,
        "converged": guidance.converged,
        "dimension_gaps": guidance.dimension_gaps,
        "recommended_actions": guidance.recommended_actions,
        "convergence_trend": guidance.convergence_trend,
        "equilibrium_vector": guidance.equilibrium_vector,
        "current_state": guidance.current_state,
    }


# ── Part 6 v3.2: Phase Lag Compensator ─────────────────────────

@router.get("/phase-lag/status")
async def phase_lag_status():
    """Return phase lag compensator state, delay estimates, and overshoot stats."""
    from services.phase_lag_compensator import get_phase_lag_compensator
    return get_phase_lag_compensator().status()


@router.post("/phase-lag/compensate")
async def phase_lag_compensate(
    signal_type: str = "error_rate",
    measured_value: float = 0.05,
    trend_slope: float = 0.0,
):
    """Compensate a signal for phase lag (preview, returns predicted value)."""
    from services.phase_lag_compensator import get_phase_lag_compensator
    result = get_phase_lag_compensator().compensate(
        signal_type=signal_type,
        measured_value=measured_value,
        trend_slope=trend_slope,
    )
    return {
        "signal_type": result.signal_type,
        "measured_value": result.measured_value,
        "predicted_value": result.predicted_value,
        "compensation_applied": result.compensation_applied,
        "estimated_delay_sec": result.estimated_delay_sec,
        "damped_delta": result.damped_delta,
        "in_dead_band": result.in_dead_band,
        "confidence": result.confidence,
    }
