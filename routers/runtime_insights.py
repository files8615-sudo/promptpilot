"""
routers/runtime_insights.py
─────────────────────────────
Runtime Insights Dashboard API

Exposes the live state of the AI orchestration runtime to operators and
authorized enterprise users. This is the product layer that makes the
"orchestration intelligence" visible and trustworthy.

Endpoints:
  GET  /api/runtime/insights              — full system snapshot
  GET  /api/runtime/insights/state        — current FSM state + behaviour
  GET  /api/runtime/insights/providers    — per-provider health, freeze, pressure
  GET  /api/runtime/insights/economics    — budget caps, saturation, margins
  GET  /api/runtime/insights/evaluation   — P8 EQS scores per provider/model
  GET  /api/runtime/insights/forecaster   — P8 ROI savings vs baseline strategies
  GET  /api/runtime/insights/explain/{request_id}  — explain a recorded decision
  GET  /api/runtime/insights/replay       — run a named scenario and return result
  POST /api/runtime/insights/state/force  — admin: force FSM state (admin-only)
  POST /api/runtime/insights/provider/{provider}/unfreeze — admin: unfreeze a route

Authentication:
  All endpoints require a valid session (get_current_user_required).
  Force/unfreeze endpoints additionally require admin role.
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from services.auth_service import get_current_user_required

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/runtime",
    tags=["Runtime Insights"],
)


# ── Response models ────────────────────────────────────────────────────────────

class ForceStateRequest(BaseModel):
    state: str
    reason: Optional[str] = "admin_override"

class PromptScoreRequest(BaseModel):
    prompt: str


# ── Helpers ────────────────────────────────────────────────────────────────────

def _get_coordinator():
    from services.coordination.runtime_coordinator import get_runtime_coordinator
    return get_runtime_coordinator()


def _get_state_machine():
    from services.coordination.runtime_state_machine import get_state_machine
    return get_state_machine()


def _get_profitability():
    from services.routing.profitability_engine import get_profitability_engine
    return get_profitability_engine()


def _get_stability():
    from services.routing.economic_stability import get_economic_stability
    return get_economic_stability()


def _get_trace_recorder():
    from services.coordination.replay_harness import get_trace_recorder
    return get_trace_recorder()


# ── Endpoints ──────────────────────────────────────────────────────────────────

@router.get("/insights")
async def get_full_insights(
    current_user=Depends(get_current_user_required),
):
    """
    Full system snapshot:
      - Runtime FSM state + behaviour matrix
      - Provider health (freeze / pressure status)
      - Economic stability (budgets, saturation)
      - Profitability metrics
      - Recent trace buffer size
    """
    coordinator   = _get_coordinator()
    state_machine = _get_state_machine()

    try:
        coord_snap = await coordinator.get_snapshot()
    except Exception:
        coord_snap = {}

    try:
        profit_metrics = await _get_profitability().get_metrics()
    except Exception:
        profit_metrics = {}

    stability_snap = _get_stability().snapshot()
    fsm_snap       = state_machine.snapshot()
    trace_count    = len(_get_trace_recorder())

    return {
        "runtime_state":     fsm_snap,
        "coordinator":       coord_snap,
        "economics":         stability_snap,
        "profitability":     profit_metrics,
        "trace_buffer_size": trace_count,
        "meta": {
            "version": "v3",
            "description": "Autonomous AI Runtime — Live Orchestration Snapshot",
        },
    }


@router.get("/insights/state")
async def get_runtime_state(
    current_user=Depends(get_current_user_required),
):
    """Current FSM state with behaviour matrix."""
    sm = _get_state_machine()
    return {
        "snapshot":  sm.snapshot(),
        "behaviour": sm.get_behaviour(),
    }


@router.get("/insights/providers")
async def get_provider_insights(
    current_user=Depends(get_current_user_required),
):
    """Per-provider health: freeze status, pressure, margins, saturation."""
    coordinator = _get_coordinator()
    try:
        coord_snap = await coordinator.get_snapshot()
    except Exception:
        coord_snap = {"frozen_providers": [], "pressure_providers": []}

    profit_eng = _get_profitability()
    stability  = _get_stability()

    providers = ["openai", "anthropic", "gemini", "groq", "minimax"]
    result = {}
    for p in providers:
        result[p] = {
            "frozen":           p in coord_snap.get("frozen_providers", []),
            "under_pressure":   p in coord_snap.get("pressure_providers", []),
            "margin_pct":       round(profit_eng.get_provider_margin_sync(p) * 100, 2),
            "hourly_cost_usd":  round(stability.get_hourly_cost_sync(p), 6),
            "over_budget":      stability.is_over_budget_sync(p),
            "current_rps":      round(stability.get_current_rps_sync(p), 2),
            "saturation_factor": round(stability.get_saturation_factor_sync(p), 4),
            "budget_factor":    round(stability.get_budget_factor_sync(p), 4),
        }

    return {
        "providers":          result,
        "emergency_override": coord_snap.get("emergency_override"),
        "degradation_mode":   coord_snap.get("degradation_mode", "normal"),
    }


@router.get("/insights/economics")
async def get_economic_snapshot(
    current_user=Depends(get_current_user_required),
):
    """Economic stability snapshot: budgets, saturation, damped costs."""
    stability = _get_stability()
    return {
        "stability":          stability.snapshot(),
        "config": {
            "hourly_budget_usd":        float(__import__("os").getenv("ECON_HOURLY_BUDGET_USD", "5.0")),
            "saturation_pressure_pct":  float(__import__("os").getenv("ECON_SATURATION_PRESSURE_PCT", "0.80")),
            "cost_ema_alpha":           float(__import__("os").getenv("ECON_COST_EMA_ALPHA", "0.15")),
        },
    }


@router.get("/insights/explain/{request_id}")
async def explain_routing_decision(
    request_id: str,
    current_user=Depends(get_current_user_required),
):
    """
    Human-readable explanation of a specific routing decision.
    Looks up the trace in the in-memory recorder (last 1000 decisions).
    """
    recorder = _get_trace_recorder()
    traces   = recorder.get_traces()

    trace = next((t for t in traces if t.request_id == request_id), None)
    if not trace:
        raise HTTPException(
            status_code=404,
            detail=f"Request ID '{request_id}' not found in recent trace buffer ({len(traces)} entries). "
                   "Only the most recent 1,000 requests are retained.",
        )

    return {
        "request_id":     trace.request_id,
        "timestamp":      trace.timestamp,
        "runtime_state":  trace.runtime_state,
        "provider":       trace.provider,
        "model":          trace.model,
        "tier":           trace.tier,
        "cost_usd":       trace.cost_usd,
        "margin_pct":     trace.margin_pct,
        "latency_p95_ms": trace.latency_p95,
        "degraded":       trace.degraded,
        "reasons_raw":    trace.reasons.split(" | ") if trace.reasons else [],
        "plan_code":      trace.plan_code,
        "region":         trace.region,
        "cache_reuse_status": "CACHE" in (trace.reasons or ""),
        "avoided_premium_escalation": trace.tier != "high" and "EQS_ESCALATION" not in (trace.reasons or ""),
        "why_model_selected": trace.reasons,
    }


@router.get("/insights/replay")
async def replay_scenario(
    scenario: str = Query(
        ...,
        description="Scenario name: outage_all_primaries | retry_storm | margin_collapse | cache_poisoning",
    ),
    current_user=Depends(get_current_user_required),
):
    """
    Run a named built-in failure scenario through the current engine in dry-run mode.
    Returns regression report — safe-to-deploy if regression rate ≤ 5%.
    """
    from services.coordination.replay_harness import get_replay_harness
    harness = get_replay_harness()
    try:
        result = harness.replay_scenario(scenario)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return {
        "scenario":          scenario,
        "total_traces":      result.total_traces,
        "matched":           result.matched,
        "regressions":       result.regressions,
        "regression_rate":   round(result.regression_rate, 4),
        "avg_cost_delta":    round(result.avg_cost_delta, 8),
        "safe_to_deploy":    result.is_safe_to_deploy(),
        "provider_changes":  result.provider_changes,
        "tier_changes":      result.tier_changes,
        "report":            result.regression_report(),
    }


# ── Admin endpoints ─────────────────────────────────────────────────────────────


# ── P8: Evaluation Intelligence Endpoints ───────────────────────────────────────

@router.get("/insights/evaluation")
async def get_evaluation_insights(
    current_user=Depends(get_current_user_required),
):
    """
    P8 Runtime Evaluation Intelligence — Live EQS Dashboard.

    Returns:
      - Per-provider/model Effective Quality Scores (EQS)
      - Escalation rate and outcome statistics
      - Shadow router metrics
      - Evaluator configuration parameters
    """
    try:
        from services.routing.runtime_evaluator import get_runtime_evaluator
        evaluator = get_runtime_evaluator()
        all_eqs   = evaluator.get_all_eqs()
        metrics   = evaluator.get_metrics()
    except Exception as exc:
        logger.warning("evaluation_insights.evaluator_unavailable: %s", exc)
        all_eqs = []
        metrics = {}

    shadow_metrics = {}
    try:
        from services.routing.shadow_router import get_shadow_router
        shadow_metrics = get_shadow_router().get_metrics()
    except Exception:
        pass

    return {
        "provider_scores":   [eqs.to_dict() for eqs in all_eqs],
        "evaluator_metrics": metrics,
        "shadow_metrics":    shadow_metrics,
        "meta": {
            "description": "Outcome-Based Escalation Intelligence — Effective Quality Scores",
            "version":     "p8",
        },
    }

# ── P9: Highest ROI Insights Endpoints ──────────────────────────────────────────

@router.get("/insights/roi/monthly")
async def get_monthly_roi(
    current_user=Depends(get_current_user_required),
):
    """
    P9/P11 Live ROI Dashboard.

    Returns aggregated savings and performance metrics for the current
    operational window. Powers the Forecasting & ROI UI:

      This month:
        $312 saved
        18 premium escalations avoided
        41% cache reuse
        27% lower avg latency
    """
    try:
        from services.routing.savings_tracker import get_savings_tracker
        snapshot = get_savings_tracker().get_snapshot()
        return {
            # Dollar savings breakdown
            "saved_via_optimization_usd":            snapshot.saved_via_optimization_usd,
            "avoided_via_cache_reuse_usd":           snapshot.avoided_via_cache_reuse_usd,
            "avoided_via_escalation_prevention_usd": snapshot.avoided_via_escalation_prevention_usd,
            "total_savings_usd":                     snapshot.total_savings_usd,
            # Count-based metrics for the UI headline numbers
            "escalations_avoided_count": snapshot.escalations_avoided_count,
            "cache_hits_count":          snapshot.cache_hits_count,
            "total_requests":            snapshot.total_requests,
            "cache_reuse_pct":           snapshot.cache_reuse_pct,
            # Latency improvement
            "latency_savings_ms":    snapshot.latency_savings_ms,
            "avg_latency_saving_ms": snapshot.avg_latency_saving_ms,
            # Full dict for completeness
            "detail": snapshot.to_dict(),
        }
    except Exception as exc:
        logger.error(f"Error fetching ROI: {exc}")
        raise HTTPException(status_code=500, detail="Internal tracking error")

@router.post("/insights/prompt/score")
async def score_prompt(
    body: PromptScoreRequest,
    current_user=Depends(get_current_user_required),
):
    """
    Returns a 5-axis Prompt Optimization Score (0-100) and efficiency breakdown.

    Axes:
      token_efficiency           — information density
      cacheability               — absence of volatile/time-sensitive references
      routing_friendliness       — cheapest tier likelihood
      ambiguity_score            — specificity and clarity
      escalation_probability     — inverse likelihood of needing premium model

    Overall score = weighted average of all five axes.
    """
    try:
        from services.routing.prompt_optimizer import get_prompt_optimizer
        optimizer = get_prompt_optimizer()
        res = optimizer.score_prompt(body.prompt)
        return {
            "prompt_efficiency_score": res.overall_score,
            "label": f"Prompt Efficiency: {res.overall_score}/100",
            "breakdown": res.to_dict(),
        }
    except Exception as exc:
        logger.error(f"Error scoring prompt: {exc}")
        raise HTTPException(status_code=500, detail="Internal scoring error")

@router.get("/insights/token-attribution")
async def get_token_attribution(
    tenant_key: str = Query(
        "default", description="Tenant key to fetch attribution for"
    ),
    current_user=Depends(get_current_user_required),
):
    """
    P12 Enterprise Optimization — Token-Level Cost Attribution.
    
    Exposes token breakdown to identify cost drivers:
      - system_prompt vs. user_prompt vs. history vs. retrieval vs. workspace
      - output waste detection (allocated budget - actual output)
    """
    try:
        from services.routing.token_attribution import get_token_attributor
        attributor = get_token_attributor()
        
        return {
            "tenant": tenant_key,
            "top_cost_drivers": attributor.get_top_cost_drivers(tenant_key, n=4),
            "waste_report": attributor.get_waste_report(tenant_key),
            "aggregate_stats": attributor.get_aggregate_stats(tenant_key),
            "meta": {
                "description": "Token-level cost attribution for optimization analytics",
                "version": "p12"
            }
        }
    except Exception as exc:
        logger.error(f"Error fetching token attribution: {exc}")
        raise HTTPException(status_code=500, detail="Internal attribution error")


@router.get("/insights/capabilities")
async def get_capability_matrix(
    current_user=Depends(get_current_user_required),
):
    """
    P11 Provider Capability Intelligence Matrix.

    Returns structured capability scores for all known provider/model pairs
    across five dimensions:
      - structured_output_reliability
      - tool_calling_reliability
      - long_context_robustness
      - code_edit_fidelity
      - multilingual_performance

    Also returns any live capability degradations from the CapabilityLearner.
    """
    try:
        from services.routing.capability_matrix import get_all_capabilities, get_capability_learner
        matrix   = get_all_capabilities()
        learner  = get_capability_learner()
        degradations = learner.get_metrics()
    except Exception as exc:
        logger.error("capability_matrix.error: %s", exc)
        raise HTTPException(status_code=500, detail=f"Capability matrix error: {str(exc)}")

    return {
        "capability_matrix":  matrix,
        "total_models":       len(matrix),
        "live_degradations":  degradations,
        "meta": {
            "description": "Provider Capability Intelligence Matrix — benchmark-calibrated scores",
            "version":     "p11",
            "dimensions": [
                "structured_output_reliability",
                "tool_calling_reliability",
                "long_context_robustness",
                "code_edit_fidelity",
                "multilingual_performance",
            ],
            "threshold_for_hard_filter": 0.85,
        },
    }


@router.get("/insights/forecaster")
async def get_forecaster_report(
    monthly_revenue_usd: float = Query(
        1000.0, description="Monthly platform revenue in USD (used for margin calculation)"
    ),
    monthly_tokens_m: float = Query(
        100.0, description="Projected monthly token volume in millions"
    ),
    current_user=Depends(get_current_user_required),
):
    """
    P8 Usage Forecaster — ROI & Cost Savings Projection.

    Compares Outcome-Based Routing against:
      - Static Premium Routing (100% GPT-4o/Claude)
      - Pure Heuristic Routing (complexity-only escalation)

    Returns projected monthly savings, quality deltas, and margin improvement.
    """
    try:
        from services.routing.usage_forecaster import get_usage_forecaster
        forecaster = get_usage_forecaster()
        report     = forecaster.forecast(
            monthly_revenue_usd=monthly_revenue_usd,
            monthly_tokens_m=monthly_tokens_m,
            use_live_eqs=True,
        )
        cost_table = forecaster.provider_cost_table()
    except Exception as exc:
        logger.error("forecaster.error: %s", exc)
        raise HTTPException(status_code=500, detail=f"Forecaster error: {str(exc)}")

    return {
        "forecast":         report.to_dict(),
        "provider_costs":   cost_table,
        "meta": {
            "description":  "Outcome-Based Routing ROI vs Static and Heuristic Baselines",
            "version":      "p8",
            "inputs": {
                "monthly_revenue_usd": monthly_revenue_usd,
                "monthly_tokens_m":    monthly_tokens_m,
            },
        },
    }


# ── Admin endpoints ─────────────────────────────────────────────────────────────

@router.post("/insights/state/force")
async def force_runtime_state(
    body: ForceStateRequest,
    current_user=Depends(get_current_user_required),
):
    """
    Admin: Force the runtime FSM into a specific state.
    Use with caution — intended for emergency operations only.
    """
    from services.coordination.runtime_state_machine import RuntimeState, get_state_machine

    # Basic role check — extend with full RBAC as needed
    is_admin = getattr(current_user, "is_admin", False) or \
               getattr(current_user, "role", "") in ("admin", "superadmin")
    if not is_admin:
        raise HTTPException(status_code=403, detail="Admin access required to force runtime state")

    try:
        state = RuntimeState(body.state.upper())
    except ValueError:
        valid = [s.value for s in RuntimeState]
        raise HTTPException(status_code=400, detail=f"Invalid state '{body.state}'. Valid: {valid}")

    sm = get_state_machine()
    await sm.force_state(state, reason=body.reason or "admin_override")
    logger.warning(
        "runtime_insights.force_state state=%s reason=%s user=%s",
        state.value, body.reason, getattr(current_user, "id", "?"),
    )
    return {"status": "ok", "forced_state": state.value, "reason": body.reason}


@router.post("/insights/provider/{provider}/unfreeze")
async def unfreeze_provider(
    provider: str,
    current_user=Depends(get_current_user_required),
):
    """Admin: Immediately unfreeze a frozen provider route."""
    is_admin = getattr(current_user, "is_admin", False) or \
               getattr(current_user, "role", "") in ("admin", "superadmin")
    if not is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")

    coordinator = _get_coordinator()
    await coordinator.unfreeze_route(provider)
    await coordinator.set_provider_pressure(provider, False)
    logger.warning(
        "runtime_insights.unfreeze_provider provider=%s user=%s",
        provider, getattr(current_user, "id", "?"),
    )
    return {"status": "ok", "provider": provider, "action": "unfrozen"}
