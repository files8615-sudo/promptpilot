from __future__ import annotations

import json
import logging
from typing import Any, Optional

import shared_state

logger = logging.getLogger(__name__)

_GLOBAL_TRACE_KEY = "gov:traces:recent"
_GLOBAL_TRACE_MAX = 500  # keep last 500 requests in the governance list


def _build_default_stats(user_key: str) -> dict[str, Any]:
    return {
        "user_id": user_key,
        "total_requests": 0,
        "total_cost_usd": 0.0,
        "total_cost_saved_usd": 0.0,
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


async def persist_trace_payload(
    trace_payload: dict[str, Any],
    user_id: Optional[str],
    org_id: Optional[int],
    redis_client=None,
) -> None:
    r = redis_client or shared_state.redis_client
    if not r:
        return

    trace_id = str(trace_payload.get("trace_id") or "").strip()
    if not trace_id:
        return

    if org_id is None:
        raise ValueError("org_id is required for trace persistence")
    user_key = str(user_id or trace_payload.get("user_id") or "").strip()
    if not user_key:
        raise ValueError("user_id is required for trace persistence")
    org_scope = f"org:{int(org_id)}"
    roi_audit = trace_payload.get("roi_audit") or {}
    trust_assurance = trace_payload.get("trust_assurance") or {}
    workflow_profile = trace_payload.get("workflow_profile") or roi_audit.get("workflow_profile") or {}
    workflow_id = workflow_profile.get("id", "general")
    delta = roi_audit.get("delta") or {}
    trust = roi_audit.get("trust_signals") or {}
    tokens_saved = int(trace_payload.get("tokens_saved") or 0)
    compression_pct = float(trace_payload.get("compression_pct") or 0.0)
    cost_usd = float(trace_payload.get("cost_usd") or 0.0)
    model = trace_payload.get("model") or "unknown"

    try:
        trace_payload["org_id"] = org_id
        await r.set(f"{org_scope}:trace:{trace_id}", json.dumps(trace_payload), ex=86400)
        await r.lpush(f"{org_scope}:user_traces:{user_key}", trace_id)
        await r.ltrim(f"{org_scope}:user_traces:{user_key}", 0, 199)

        stats_key = f"{org_scope}:user_stats:{user_key}"
        stats_raw = await r.get(stats_key)
        stats = json.loads(stats_raw) if stats_raw else _build_default_stats(user_key)

        prev_requests = int(stats.get("total_requests", 0))
        new_requests = prev_requests + 1
        prev_avg = float(stats.get("avg_compression_pct", 0.0))
        new_avg = ((prev_avg * prev_requests) + compression_pct) / max(new_requests, 1)

        stats["total_requests"] = new_requests
        stats["total_cost_usd"] = float(stats.get("total_cost_usd", 0.0)) + cost_usd
        stats["total_cost_saved_usd"] = float(stats.get("total_cost_saved_usd", 0.0)) + float(delta.get("cost_saved_usd", 0.0))
        stats["total_tokens_saved"] = int(stats.get("total_tokens_saved", 0)) + tokens_saved
        stats["avg_compression_pct"] = float(new_avg)

        model_dist = stats.get("model_distribution") or {}
        model_dist[model] = int(model_dist.get(model, 0)) + 1
        stats["model_distribution"] = model_dist

        workflow_breakdown = stats.get("workflow_breakdown") or {}
        workflow_stats = workflow_breakdown.get(
            workflow_id,
            {
                "workflow_profile": workflow_profile,
                "audited_requests": 0,
                "baseline_cost_usd": 0.0,
                "optimized_cost_usd": 0.0,
                "net_savings_usd": 0.0,
                "avg_quality_delta": 0.0,
                "avg_control_plane_overhead_ms": 0.0,
                "avg_compression_pct": 0.0,
                "fallback_count": 0,
                "quality_regression_count": 0,
            },
        )
        prior_workflow_requests = int(workflow_stats.get("audited_requests", 0))
        next_workflow_requests = prior_workflow_requests + 1
        workflow_stats["workflow_profile"] = workflow_profile
        workflow_stats["audited_requests"] = next_workflow_requests
        workflow_stats["baseline_cost_usd"] = float(workflow_stats.get("baseline_cost_usd", 0.0)) + float(
            (roi_audit.get("baseline") or {}).get("estimated_cost_usd", 0.0)
        )
        workflow_stats["optimized_cost_usd"] = float(workflow_stats.get("optimized_cost_usd", 0.0)) + float(
            (roi_audit.get("optimized") or {}).get("actual_cost_usd", 0.0)
        )
        workflow_stats["net_savings_usd"] = float(workflow_stats.get("net_savings_usd", 0.0)) + float(
            delta.get("cost_saved_usd", 0.0)
        )
        workflow_stats["avg_quality_delta"] = (
            (float(workflow_stats.get("avg_quality_delta", 0.0)) * prior_workflow_requests) + float(delta.get("quality_delta", 0))
        ) / max(next_workflow_requests, 1)
        workflow_stats["avg_control_plane_overhead_ms"] = (
            (float(workflow_stats.get("avg_control_plane_overhead_ms", 0.0)) * prior_workflow_requests)
            + float(delta.get("control_plane_overhead_ms", 0.0))
        ) / max(next_workflow_requests, 1)
        workflow_stats["avg_compression_pct"] = (
            (float(workflow_stats.get("avg_compression_pct", 0.0)) * prior_workflow_requests)
            + compression_pct
        ) / max(next_workflow_requests, 1)
        workflow_stats["fallback_count"] = int(workflow_stats.get("fallback_count", 0)) + int(
            bool(trust.get("fallback_triggered"))
        )
        workflow_stats["quality_regression_count"] = int(workflow_stats.get("quality_regression_count", 0)) + int(
            bool(trust.get("quality_regression"))
        )
        workflow_breakdown[workflow_id] = workflow_stats
        stats["workflow_breakdown"] = workflow_breakdown

        deployment_safety = stats.get("deployment_safety") or {}
        deployment_safety["audited_requests"] = int(deployment_safety.get("audited_requests", 0)) + 1
        deployment_safety["fallback_count"] = int(deployment_safety.get("fallback_count", 0)) + int(
            bool(trust.get("fallback_triggered"))
        )
        deployment_safety["quality_regression_count"] = int(deployment_safety.get("quality_regression_count", 0)) + int(
            bool(trust.get("quality_regression"))
        )
        deployment_safety["pass_through_ready"] = True
        deployment_safety["rollback_ready"] = True
        stats["deployment_safety"] = deployment_safety

        recent = stats.get("recent_traces") or []
        recent.insert(
            0,
            {
                "trace_id": trace_id,
                "created_at": trace_payload.get("created_at"),
                "cost_usd": cost_usd,
                "compression_pct": compression_pct,
                "tokens_saved": tokens_saved,
                "workflow_profile": workflow_id,
                "quality_delta": int(delta.get("quality_delta", 0)),
                "cost_saved_usd": float(delta.get("cost_saved_usd", 0.0)),
                "traffic_type": str(trace_payload.get("traffic_type") or "real"),
                "confidence": ((trust_assurance.get("confidence") or {}).get("confidence") or "low"),
                "deploy_recommendation": ((trust_assurance.get("deployment") or {}).get("deploy_recommendation") or "do_not_enable"),
                "aha_moment": roi_audit.get("aha_moment", ""),
            },
        )
        stats["recent_traces"] = recent[:20]

        await r.set(stats_key, json.dumps(stats), ex=86400)
    except Exception as exc:
        logger.warning("Failed to persist observability trace for %s: %s", trace_id, exc)


# ── Governance TraceStore ──────────────────────────────────────────────────────
# A separate, lightweight Redis list for the governance decision-trace explorer.
# The governance router calls get_trace_store().list_recent() / .get().
# The pipeline_service calls get_trace_store().persist_decision_trace().

class TraceStore:
    """Redis-backed store for governance decision traces."""

    _KEY_LIST = _GLOBAL_TRACE_KEY
    _KEY_DETAIL = "gov:trace:{}"

    def __init__(self, redis_client=None):
        self._r = redis_client

    def _client(self):
        return self._r or shared_state.redis_client

    async def persist_decision_trace(
        self,
        request_id: str,
        decision_trace: dict[str, Any],
        extra: Optional[dict] = None,
    ) -> None:
        """Store a compact governance trace record. Fire-and-forget safe."""
        r = self._client()
        if not r or not request_id:
            return
        import time as _time
        record: dict[str, Any] = {
            "request_id": request_id,
            "ts": _time.time(),
            **decision_trace,
            **(extra or {}),
        }
        try:
            serialized = json.dumps(record)
            pipe = r.pipeline()
            pipe.set(self._KEY_DETAIL.format(request_id), serialized, ex=86400)
            pipe.lpush(self._KEY_LIST, serialized)
            pipe.ltrim(self._KEY_LIST, 0, _GLOBAL_TRACE_MAX - 1)
            await pipe.execute()
        except Exception as exc:
            logger.debug("TraceStore.persist_decision_trace failed: %s", exc)

    async def list_recent(self, limit: int = 50, offset: int = 0) -> list[dict]:
        r = self._client()
        if not r:
            return []
        try:
            import asyncio as _asyncio
            raw_list = await _asyncio.wait_for(
                r.lrange(self._KEY_LIST, offset, offset + limit - 1),
                timeout=0.5,
            )
            result = []
            for item in (raw_list or []):
                try:
                    result.append(json.loads(item))
                except Exception:
                    pass
            return result
        except Exception as exc:
            logger.debug("TraceStore.list_recent failed: %s", exc)
            return []

    async def get(self, request_id: str) -> Optional[dict]:
        r = self._client()
        if not r:
            return None
        try:
            import asyncio as _asyncio
            raw = await _asyncio.wait_for(
                r.get(self._KEY_DETAIL.format(request_id)),
                timeout=0.3,
            )
            return json.loads(raw) if raw else None
        except Exception as exc:
            logger.debug("TraceStore.get failed: %s", exc)
            return None


_trace_store: Optional[TraceStore] = None


def get_trace_store() -> TraceStore:
    global _trace_store
    if _trace_store is None:
        _trace_store = TraceStore()
    return _trace_store
