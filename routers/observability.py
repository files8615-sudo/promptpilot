"""
Observability Endpoints -- Trace & ROI Metrics API

Provides endpoints to query execution traces and aggregate ROI metrics.
"""
from __future__ import annotations

import logging
from fastapi import APIRouter, Depends, HTTPException, Request
from typing import Optional
from datetime import datetime, timezone

from services.auth_service import get_current_user_required
from services.tenant_context import bind_db_tenant_context, require_requested_org_id, resolve_tenant_context
from services.redis_client_wrapper import get_redis_wrapper
from services.workflow_roi import list_workflow_profiles, summarize_workflow_rollup
from database.models import AsyncSessionLocal
import json

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Observability"])


def _decode_trace_payload(trace_data: str | bytes | dict | None) -> dict:
    if not trace_data:
        return {}
    if isinstance(trace_data, dict):
        return trace_data
    if isinstance(trace_data, bytes):
        trace_data = trace_data.decode("utf-8")
    return json.loads(trace_data)


def _assert_trace_access(trace_json: dict, current_user: str, org_id: int) -> None:
    trace_owner = str(trace_json.get("user_id") or "").strip()
    if not trace_owner:
        raise HTTPException(status_code=403, detail="Trace ownership metadata missing")
    if trace_owner != str(current_user):
        raise HTTPException(status_code=403, detail="Trace does not belong to the current user")
    if int(trace_json.get("org_id") or -1) != int(org_id):
        raise HTTPException(status_code=403, detail="Trace does not belong to the current organization")


@router.get("/api/observability/workflow-profiles")
async def get_workflow_profiles():
    return {
        "profiles": list_workflow_profiles(),
    }


@router.get("/api/observability/trace/{trace_id}")
async def get_trace_events(
    trace_id: str,
    request: Request,
    current_user: str = Depends(get_current_user_required),
):
    """
    Fetch full timeline of trace events for a request.
    
    Returns:
        {
            "trace_id": "...",
            "events": [
                {
                    "timestamp": 1234567890.123,
                    "phase": "classify",
                    "decision": "complexity_score=0.72",
                    "duration_ms": 45,
                    "data": {"complexity_score": 0.72}
                },
                ...
            ],
            "summary": {
                "total_duration_ms": 450,
                "phases": ["classify", "route", "compress", ...],
                "model_selected": "gpt-4-turbo",
                "cost_usd": 0.025,
            }
        }
    """
    try:
        async with AsyncSessionLocal() as db:
            tenant = await resolve_tenant_context(
                db,
                subject=current_user,
                requested_org_id=require_requested_org_id(request),
            )
            await bind_db_tenant_context(db, tenant)

        wrapper = get_redis_wrapper()
        key = f"org:{tenant.org_id}:trace:{trace_id}"
        
        # Fetch trace data from Redis
        trace_data = await wrapper.execute(
            lambda r: r.get(key),
            fallback_value=None,
            label="trace_get",
        )
        
        if not trace_data:
            raise HTTPException(status_code=404, detail=f"Trace {trace_id} not found")
        
        trace_json = _decode_trace_payload(trace_data)
        _assert_trace_access(trace_json, current_user, tenant.org_id)
        return trace_json
        
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Failed to fetch trace %s: %s", trace_id, exc)
        raise HTTPException(status_code=500, detail="Failed to fetch trace")


@router.get("/api/observability/user-stats")
async def get_user_observability_stats(
    request: Request,
    current_user: str = Depends(get_current_user_required),
):
    """
    Aggregate ROI metrics for current user.
    
    Returns:
        {
            "user_id": "...",
            "total_requests": 42,
            "total_cost_usd": 1.24,
            "total_tokens_saved": 15000,
            "avg_compression_pct": 53,
            "model_distribution": {
                "gpt-4-turbo": 0.45,
                "llama-3.1-8b": 0.35,
                "claude-3-sonnet": 0.20,
            },
            "recent_traces": [
                {"trace_id": "...", "cost_usd": 0.025, "compression_pct": 62},
                ...
            ]
        }
    """
    try:
        async with AsyncSessionLocal() as db:
            tenant = await resolve_tenant_context(
                db,
                subject=current_user,
                requested_org_id=require_requested_org_id(request),
            )
            await bind_db_tenant_context(db, tenant)
        wrapper = get_redis_wrapper()
        stats_key = f"org:{tenant.org_id}:user_stats:{current_user}"
        
        # Fetch aggregated stats from Redis
        stats_data = await wrapper.execute(
            lambda r: r.get(stats_key),
            fallback_value=None,
            label="user_stats_get",
        )
        
        if not stats_data:
            # Return empty stats if user has no history
            return {
                "user_id": current_user,
                "total_requests": 0,
                "total_cost_usd": 0.0,
                "total_tokens_saved": 0,
                "avg_compression_pct": 0.0,
                "model_distribution": {},
                "recent_traces": [],
                "workflow_breakdown": {},
                "deployment_safety": {
                    "audited_requests": 0,
                    "fallback_count": 0,
                    "quality_regression_count": 0,
                    "pass_through_ready": True,
                    "rollback_ready": True,
                },
            }
        
        stats_json = json.loads(stats_data)
        return stats_json
        
    except Exception as exc:
        logger.error("Failed to fetch user stats for %s: %s", current_user, exc)
        raise HTTPException(status_code=500, detail="Failed to fetch user stats")


@router.get("/api/observability/recent-traces")
async def get_recent_traces(
    limit: int = 20,
    request: Request = None,
    current_user: str = Depends(get_current_user_required),
):
    """
    Get recent trace IDs for current user.
    
    Returns:
        {
            "user_id": "...",
            "traces": [
                {
                    "trace_id": "...",
                    "created_at": "2026-04-23T10:30:45Z",
                    "cost_usd": 0.025,
                    "tokens_saved": 750,
                    "model": "gpt-4-turbo",
                }
            ]
        }
    """
    try:
        async with AsyncSessionLocal() as db:
            tenant = await resolve_tenant_context(
                db,
                subject=current_user,
                requested_org_id=require_requested_org_id(request),
            )
            await bind_db_tenant_context(db, tenant)
        wrapper = get_redis_wrapper()
        
        # Fetch list of recent trace IDs for this user
        traces_key = f"org:{tenant.org_id}:user_traces:{current_user}"
        trace_ids = await wrapper.execute(
            lambda r: r.lrange(traces_key, 0, limit - 1),
            fallback_value=[],
            label="recent_traces_get",
        )
        
        traces = []
        for trace_id in (trace_ids or []):
            trace_id_str = trace_id.decode() if isinstance(trace_id, bytes) else trace_id
            key = f"org:{tenant.org_id}:trace:{trace_id_str}"
            trace_data = await wrapper.execute(
                lambda r: r.get(key),
                fallback_value=None,
                label=f"trace_get_{trace_id_str}",
            )
            if trace_data:
                trace_json = _decode_trace_payload(trace_data)
                traces.append({
                    "trace_id": trace_id_str,
                    "created_at": datetime.fromtimestamp(trace_json.get("created_at", 0), tz=timezone.utc).isoformat(),
                    "cost_usd": trace_json.get("cost_usd", 0.0),
                    "tokens_saved": trace_json.get("tokens_saved", 0),
                    "model": trace_json.get("model", "unknown"),
                    "workflow_profile": (trace_json.get("workflow_profile") or {}).get("id", "general"),
                    "traffic_type": trace_json.get("traffic_type", "real"),
                    "quality_delta": ((trace_json.get("roi_audit") or {}).get("delta") or {}).get("quality_delta", 0),
                    "cost_saved_usd": ((trace_json.get("roi_audit") or {}).get("delta") or {}).get("cost_saved_usd", 0.0),
                    "confidence": ((trace_json.get("trust_assurance") or {}).get("confidence") or {}).get("confidence", "low"),
                    "deploy_recommendation": ((trace_json.get("trust_assurance") or {}).get("deployment") or {}).get("deploy_recommendation", "do_not_enable"),
                    "aha_moment": (trace_json.get("roi_audit") or {}).get("aha_moment", ""),
                })
        
        return {
            "user_id": current_user,
            "traces": traces,
        }
        
    except Exception as exc:
        logger.error("Failed to fetch recent traces for %s: %s", current_user, exc)
        raise HTTPException(status_code=500, detail="Failed to fetch recent traces")


@router.get("/api/observability/roi-summary")
async def get_roi_summary(
    request: Request,
    current_user: str = Depends(get_current_user_required),
):
    """
    Return high-level ROI summary for current user.
    
    Returns:
        {
            "user_id": "...",
            "total_cost_saved_usd": 47.25,
            "total_requests": 42,
            "avg_cost_per_request": 0.029,
            "avg_tokens_saved_pct": 53,
            "most_efficient_model": "llama-3.1-8b",
            "message": "You've saved $47.25 in LLM costs over 42 requests by optimizing prompts"
        }
    """
    try:
        async with AsyncSessionLocal() as db:
            tenant = await resolve_tenant_context(
                db,
                subject=current_user,
                requested_org_id=require_requested_org_id(request),
            )
            await bind_db_tenant_context(db, tenant)
        wrapper = get_redis_wrapper()
        stats_key = f"org:{tenant.org_id}:user_stats:{current_user}"
        
        stats_data = await wrapper.execute(
            lambda r: r.get(stats_key),
            fallback_value=None,
            label="user_stats_get",
        )
        
        if not stats_data:
            return {
                "user_id": current_user,
                "total_cost_saved_usd": 0.0,
                "total_requests": 0,
                "avg_cost_per_request": 0.0,
                "avg_tokens_saved_pct": 0.0,
                "most_efficient_model": "N/A",
                "message": "No requests yet. Start by analyzing a prompt!",
            }
        
        stats_json = json.loads(stats_data)
        total_requests = stats_json.get("total_requests", 1)
        total_cost_saved = stats_json.get("total_cost_saved_usd", 0.0)
        avg_compression = stats_json.get("avg_compression_pct", 0.0)
        model_dist = stats_json.get("model_distribution", {})
        workflow_breakdown = stats_json.get("workflow_breakdown") or {}
        deployment_safety = stats_json.get("deployment_safety") or {}
        most_efficient = max(model_dist.items(), key=lambda x: x[1])[0] if model_dist else "N/A"
        best_workflow = max(
            workflow_breakdown.items(),
            key=lambda item: float((item[1] or {}).get("net_savings_usd", 0.0)),
        )[0] if workflow_breakdown else "general"
        audited_requests = int(deployment_safety.get("audited_requests", 0))
        regression_rate = (
            float(deployment_safety.get("quality_regression_count", 0)) / max(audited_requests, 1) * 100.0
            if audited_requests
            else 0.0
        )

        return {
            "user_id": current_user,
            "total_cost_saved_usd": round(total_cost_saved, 2),
            "total_requests": total_requests,
            "avg_cost_per_request": round(stats_json.get("total_cost_usd", 0.0) / max(total_requests, 1), 6),
            "avg_tokens_saved_pct": round(avg_compression, 1),
            "most_efficient_model": most_efficient,
            "top_workflow_profile": best_workflow,
            "audited_requests": audited_requests,
            "quality_regression_rate_pct": round(regression_rate, 2),
            "message": (
                f"You've saved ${total_cost_saved:.2f} in LLM costs over {total_requests} requests "
                f"by optimizing prompts (avg {avg_compression:.0f}% token reduction)"
            ),
        }
        
    except Exception as exc:
        logger.error("Failed to calculate ROI summary for %s: %s", current_user, exc)
        raise HTTPException(status_code=500, detail="Failed to calculate ROI summary")


@router.get("/api/observability/workflow-roi-report")
async def get_workflow_roi_report(
    workflow_profile: Optional[str] = None,
    limit: int = 100,
    request: Request = None,
    current_user: str = Depends(get_current_user_required),
):
    try:
        async with AsyncSessionLocal() as db:
            tenant = await resolve_tenant_context(
                db,
                subject=current_user,
                requested_org_id=require_requested_org_id(request),
            )
            await bind_db_tenant_context(db, tenant)
        wrapper = get_redis_wrapper()
        traces_key = f"org:{tenant.org_id}:user_traces:{current_user}"
        trace_ids = await wrapper.execute(
            lambda r: r.lrange(traces_key, 0, max(0, limit - 1)),
            fallback_value=[],
            label="workflow_roi_trace_ids",
        )

        trace_payloads = []
        for trace_id in (trace_ids or []):
            trace_id_str = trace_id.decode() if isinstance(trace_id, bytes) else trace_id
            trace_data = await wrapper.execute(
                lambda r, key=f"org:{tenant.org_id}:trace:{trace_id_str}": r.get(key),
                fallback_value=None,
                label=f"workflow_roi_trace_{trace_id_str}",
            )
            if trace_data:
                trace_json = _decode_trace_payload(trace_data)
                if str(trace_json.get("user_id") or "").strip() != str(current_user):
                    continue
                if int(trace_json.get("org_id") or -1) != int(tenant.org_id):
                    continue
                trace_payloads.append(trace_json)

        report = summarize_workflow_rollup(trace_payloads, workflow_profile_id=workflow_profile)
        report["available_profiles"] = list_workflow_profiles()
        return report
    except Exception as exc:
        logger.error("Failed to build workflow ROI report for %s: %s", current_user, exc)
        raise HTTPException(status_code=500, detail="Failed to build workflow ROI report")


@router.get("/v1/observability/metrics")
async def get_observability_metrics():
    """
    Get system-wide observability metrics including cache performance,
    net margin tracking, and provider success rates and latencies.
    """
    try:
        from database.models import AsyncSessionLocal, UsageEvent
        from sqlalchemy import select, func
        
        # 1. Cache hit metrics (layer breakdown)
        cache_metrics = {
            "hit_rate_pct": 0.0,
            "layers": {}
        }
        
        async with AsyncSessionLocal() as db:
            stmt = select(
                UsageEvent.cache_layer_hit,
                func.count().label("cnt")
            ).group_by(UsageEvent.cache_layer_hit)
            res = await db.execute(stmt)
            rows = res.all()
            
            total_requests = 0
            total_hits = 0
            layer_counts = {}
            for row in rows:
                layer = row.cache_layer_hit
                count = row.cnt
                total_requests += count
                if layer:
                    total_hits += count
                    layer_counts[layer] = count
                    
            if total_requests > 0:
                cache_metrics["hit_rate_pct"] = round((total_hits / total_requests) * 100.0, 2)
            cache_metrics["layers"] = layer_counts
            
            # 2. Margin metrics: credits_charged minus provider_cost_usd
            # 1 credit = $0.0025 USD
            credit_value_usd = 0.0025
            
            stmt_margin = select(
                func.sum(UsageEvent.energy_points_used).label("total_points"),
                func.sum(UsageEvent.estimated_cost_usd).label("total_cost")
            )
            res_margin = await db.execute(stmt_margin)
            row_margin = res_margin.one()
            
            total_points = float(row_margin.total_points or 0.0)
            total_cost = float(row_margin.total_cost or 0.0)
            
            credits_charged_usd = total_points * credit_value_usd
            net_margin_usd = credits_charged_usd - total_cost
            net_margin_pct = (net_margin_usd / credits_charged_usd * 100.0) if credits_charged_usd > 0 else 100.0
            
            margin_metrics = {
                "credits_charged_usd": round(credits_charged_usd, 4),
                "provider_cost_usd": round(total_cost, 4),
                "net_margin_usd": round(net_margin_usd, 4),
                "net_margin_pct": round(net_margin_pct, 2)
            }
            
        # 3. Provider metrics (latencies and success rates) from ProviderHealthTracker in Redis
        from services.provider_health import provider_health_tracker
        provider_metrics = await provider_health_tracker.get_all_provider_metrics()
        
        return {
            "cache": cache_metrics,
            "margin": margin_metrics,
            "providers": provider_metrics
        }
    except Exception as exc:
        logger.error("Failed to retrieve observability metrics: %s", exc)
        raise HTTPException(status_code=500, detail=f"Failed to retrieve observability metrics: {str(exc)}")
