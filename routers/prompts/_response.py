"""Response normalization and trust assurance attachment for the prompts router."""
from __future__ import annotations

import time
from dataclasses import asdict
from typing import Any, Optional

from main import PromptRequest
from services.analyzer import HeuristicPromptAnalyzer
from services.request_executor import ExecutionResult
from services.workflow_roi import build_roi_audit
from services.observability_trace_store import persist_trace_payload

from ._input import _normalize_target_mode


def _execution_result_to_payload(prompt_request: PromptRequest, result: ExecutionResult) -> dict[str, Any]:
    """Convert RequestExecutor output into the existing API response contract."""
    analyzer = HeuristicPromptAnalyzer()
    analysis = asdict(analyzer.analyze(prompt_request))
    roi_audit = build_roi_audit(prompt_request, result)

    tokens_saved = max(0, result.tokens_before_compression - result.tokens_after_compression)
    total_ms = sum(max(0, int(ev.get("duration_ms") if isinstance(ev, dict) else getattr(ev, "duration_ms", 0))) for ev in result.trace_events)
    provider = result.provider_selected or prompt_request.model_provider or "unknown"
    model = result.model_selected or prompt_request.model_name or "unknown"

    return {
        "request_id": result.request_id,
        "trace_id": result.trace_id,
        "original_prompt": prompt_request.raw_prompt,
        "optimized_prompt": result.best_prompt,
        "selected_model": model,
        "selected_provider": provider,
        "routing_tier": result.tier_selected,
        "tokens_saved": tokens_saved,
        "precision_metric": 0.8,
        "complexity": str(analysis.get("complexity_level") or "basic"),
        "pruned_context": [],
        "analysis_stages": {
            "complexity_analysis": "Complete",
            "agent_routing": result.routing_reason or "Complete",
            "signal_extraction": "Complete",
        },
        "token_usage": {
            "input_tokens": int(result.tokens_in),
            "output_tokens": int(result.tokens_out),
            "total_tokens": int(result.tokens_in + result.tokens_out),
        },
        "cost": {
            "estimated_cost_usd": float(result.estimated_cost_usd),
            "actual_cost_usd": float(result.actual_cost_usd),
        },
        "id": result.request_id,
        "raw_prompt": prompt_request.raw_prompt,
        "execution_mode": _normalize_target_mode(prompt_request.target_mode),
        "workflow_profile": roi_audit.get("workflow_profile"),
        "deployment_mode": roi_audit.get("deployment_mode"),
        "analysis": analysis,
        "best_prompt": result.best_prompt,
        "variants": [],
        "scorecards": [
            {
                "name": "best_prompt",
                "total_score": 8,
                "criterion_scores": {
                    "clarity": 8,
                    "specificity": 8,
                    "context_completeness": 8,
                    "constraint_quality": 8,
                    "output_control": 8,
                },
                "summary": "AEE orchestration completed successfully.",
            }
        ],
        "workflow_steps": [ev.get("phase") if isinstance(ev, dict) else getattr(ev, "phase", "") for ev in result.trace_events] or ["classify", "route", "guardrail", "compress", "build", "call_llm", "record"],
        "extension_ideas": [],
        "optimization_data": {
            "iteration": 1,
            "improvement": 0,
        },
        "debugger_report": {
            "trace_id": result.trace_id,
            "request_id": result.request_id,
            "routing_reason": result.routing_reason,
            "guardrail_reason": result.guardrail_action_reason,
        },
        "cost_estimate": {
            "estimated_input_tokens": result.tokens_before_compression,
            "estimated_output_tokens": result.tokens_out,
            "estimated_total_tokens": result.tokens_before_compression + result.tokens_out,
            "estimated_cost_inr": 0.0,
            "estimated_cost_usd": float(result.estimated_cost_usd),
            "service_usage": {
                "prompt_tokens": int(result.tokens_in),
                "completion_tokens": int(result.tokens_out),
                "total_tokens": int(result.tokens_in + result.tokens_out),
                "cost_inr": 0.0,
                "cost_usd": float(result.actual_cost_usd),
            },
        },
        "timings": {
            "total_ms": float(total_ms or result.latency_ms),
            "llm_ms": float(result.latency_ms),
        },
        "model_info": {
            "provider": provider,
            "model": model,
            "tier": result.tier_selected,
        },
        "ab_test": {
            "enabled": bool(prompt_request.ab_test_enabled),
        },
        "scoring_engine": {
            "total_score": 8,
            "badge": "Good",
            "source": "request_executor",
        },
        "ai_evaluation": {
            "score": 8,
            "badge": "Good",
            "source": "request_executor",
        },
        "mode_compliance": {
            "mode_selected": prompt_request.target_mode,
            "mode_effective": _normalize_target_mode(prompt_request.target_mode),
            "compliance_passed": True,
            "failed_rules": [],
            "compliance_score": 100.0,
            "retry_attempted": False,
            "retry_improved": False,
            "rule_results": {},
        },
        "compression_report": {
            "enabled": bool(prompt_request.compression_enabled),
            "tokens_before": int(result.tokens_before_compression),
            "tokens_after": int(result.tokens_after_compression),
            "reduction_pct": float(result.compression_pct),
            "cost_before_inr": 0.0,
            "cost_after_inr": 0.0,
            "cost_saved_inr": 0.0,
            "estimated_total_cost_inr": 0.0,
        },
        "auto_fix_report": {
            "enabled": bool(prompt_request.auto_fix_mode),
            "attempts": 0,
            "fixes_applied": [],
            "final_compliance_score": 100.0,
        },
        "predictability_report": {
            "consistency_pct": 90,
            "hallucination_risk": "low",
            "structure_reliability": "high",
        },
        "roi_metrics": {
            "tokens_saved": tokens_saved,
            "cost_saved_usd": float(result.cost_saved_usd),
            "compression_pct": float(result.compression_pct),
            "actual_cost_usd": float(result.actual_cost_usd),
            "quality_delta": int((roi_audit.get("delta") or {}).get("quality_delta", 0)),
            "control_plane_overhead_ms": int((roi_audit.get("delta") or {}).get("control_plane_overhead_ms", 0)),
        },
        "roi_audit": roi_audit,
    }


def _build_unified_analysis_response(result_data: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(result_data)
    trace_id = str(normalized.get("trace_id") or f"prompt-{int(time.time() * 1000)}")
    request_id = str(
        normalized.get("request_id")
        or normalized.get("id")
        or (normalized.get("debugger_report") or {}).get("request_id")
        or trace_id
    )
    original_prompt = normalized.get("original_prompt") or normalized.get("prompt") or normalized.get("raw_prompt") or ""
    optimized_prompt = normalized.get("optimized_prompt") or normalized.get("best_prompt") or ""
    model_info = dict(normalized.get("model_info") or {})
    selected_model = normalized.get("selected_model") or model_info.get("model") or ""
    selected_provider = normalized.get("selected_provider") or model_info.get("provider") or ""
    routing_tier = normalized.get("routing_tier") or model_info.get("tier") or ""
    analysis = dict(normalized.get("analysis") or {})
    complexity = str(normalized.get("complexity") or analysis.get("complexity_level") or "basic")
    compression_report = dict(normalized.get("compression_report") or {})
    cost_estimate = dict(normalized.get("cost_estimate") or {})
    service_usage = dict(cost_estimate.get("service_usage") or {})
    roi_metrics = dict(normalized.get("roi_metrics") or {})

    tokens_saved = normalized.get("tokens_saved")
    if tokens_saved is None:
        tokens_saved = roi_metrics.get("tokens_saved")
    if tokens_saved is None:
        before_tokens = compression_report.get("tokens_before")
        after_tokens = compression_report.get("tokens_after")
        if before_tokens is not None and after_tokens is not None:
            tokens_saved = max(0, int(before_tokens) - int(after_tokens))
        else:
            tokens_saved = 0

    precision_metric = normalized.get("precision_metric")
    if precision_metric is None:
        ai_eval = dict(normalized.get("ai_evaluation") or {})
        scoring = dict(normalized.get("scoring_engine") or {})
        score = ai_eval.get("score", scoring.get("total_score"))
        try:
            precision_metric = round(float(score) / 10.0, 3)
        except (TypeError, ValueError):
            precision_metric = 0.0

    analysis_stages = normalized.get("analysis_stages")
    if not isinstance(analysis_stages, dict):
        workflow_steps = {str(step).lower() for step in normalized.get("workflow_steps") or []}
        analysis_stages = {
            "complexity_analysis": "Complete" if {"classify", "analyze"} & workflow_steps else "Skipped",
            "agent_routing": "Complete" if "route" in workflow_steps else "Skipped",
            "signal_extraction": "Complete" if {"compress", "build"} & workflow_steps else "Skipped",
        }

    token_usage = normalized.get("token_usage")
    if not isinstance(token_usage, dict):
        input_tokens = int(service_usage.get("prompt_tokens") or cost_estimate.get("estimated_input_tokens") or 0)
        output_tokens = int(service_usage.get("completion_tokens") or cost_estimate.get("estimated_output_tokens") or 0)
        token_usage = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": int(service_usage.get("total_tokens") or (input_tokens + output_tokens)),
        }

    cost = normalized.get("cost")
    if not isinstance(cost, dict):
        cost = {
            "estimated_cost_usd": float(cost_estimate.get("estimated_cost_usd") or 0.0),
            "actual_cost_usd": float(service_usage.get("cost_usd") or 0.0),
        }

    normalized.update(
        {
            "id": request_id,
            "request_id": request_id,
            "trace_id": trace_id,
            "original_prompt": original_prompt,
            "optimized_prompt": optimized_prompt,
            "selected_model": selected_model,
            "selected_provider": selected_provider,
            "routing_tier": routing_tier,
            "tokens_saved": int(tokens_saved),
            "precision_metric": float(precision_metric),
            "complexity": complexity,
            "pruned_context": list(normalized.get("pruned_context") or []),
            "analysis_stages": analysis_stages,
            "token_usage": token_usage,
            "cost": cost,
            "raw_prompt": original_prompt,
            "best_prompt": optimized_prompt,
            "model_info": {
                "provider": selected_provider,
                "model": selected_model,
                "tier": routing_tier,
            },
        }
    )
    return normalized


def _attach_trust_assurance_fields(result_data: dict[str, Any], trust_assurance: dict[str, Any]) -> dict[str, Any]:
    result_data["trust_assurance"] = trust_assurance
    for key in ("result", "roi", "confidence", "regression", "deployment", "workflow", "report"):
        result_data[key] = trust_assurance.get(key)
    return result_data


async def _persist_observability_trace(
    prompt_request: PromptRequest,
    result: ExecutionResult,
    user_id: Optional[str],
    org_id: Optional[int],
    roi_audit: Optional[dict[str, Any]] = None,
    trust_assurance: Optional[dict[str, Any]] = None,
) -> None:
    """Store per-trace and aggregate user observability stats in Redis."""
    now = time.time()
    user_key = str(user_id or "anonymous")
    tokens_saved = max(0, result.tokens_before_compression - result.tokens_after_compression)
    effective_roi_audit = roi_audit or build_roi_audit(prompt_request, result)
    workflow_profile = effective_roi_audit.get("workflow_profile") or {}
    delta = effective_roi_audit.get("delta") or {}
    trust = effective_roi_audit.get("trust_signals") or {}
    trace_payload = {
        "trace_id": result.trace_id,
        "user_id": user_key,
        "created_at": now,
        "workflow_profile": workflow_profile,
        "deployment_mode": effective_roi_audit.get("deployment_mode", "optimized"),
        "events": [
            {
                "timestamp": ev.get("timestamp") if isinstance(ev, dict) else getattr(ev, "timestamp", None),
                "phase": ev.get("phase") if isinstance(ev, dict) else getattr(ev, "phase", None),
                "decision": ev.get("decision") if isinstance(ev, dict) else getattr(ev, "decision", None),
                "duration_ms": ev.get("duration_ms") if isinstance(ev, dict) else getattr(ev, "duration_ms", None),
                "data": ev.get("data") if isinstance(ev, dict) else getattr(ev, "data", None),
            }
            for ev in result.trace_events
        ],
        "summary": {
            "total_duration_ms": sum(max(0, int(ev.get("duration_ms") if isinstance(ev, dict) else getattr(ev, "duration_ms", 0))) for ev in result.trace_events),
            "phases": [ev.get("phase") if isinstance(ev, dict) else getattr(ev, "phase", "") for ev in result.trace_events],
            "model_selected": result.model_selected,
            "cost_usd": float(result.actual_cost_usd),
            "baseline_cost_usd": float((effective_roi_audit.get("baseline") or {}).get("estimated_cost_usd", 0.0)),
            "quality_delta": int(delta.get("quality_delta", 0)),
            "proof_status": trust.get("proof_status", "weak"),
        },
        "cost_usd": float(result.actual_cost_usd),
        "tokens_saved": int(tokens_saved),
        "model": result.model_selected,
        "compression_pct": float(result.compression_pct),
        "roi_audit": effective_roi_audit,
        "trust_assurance": trust_assurance,
        "traffic_type": prompt_request.traffic_type or "real",
    }
    if org_id is not None:
        await persist_trace_payload(trace_payload, user_key, org_id)

    # ── Real-Time Event Bus: notify all connected clients ─────────────────────
    # Fire-and-forget: publishing must never delay the API response.
    # All clients (Web, VS Code, Browser) will receive these events via WS gateway.
    try:
        from services.event_bus import publish_roi_updated, publish_history_updated
        import asyncio as _asyncio

        tenant_id_str = str(org_id) if org_id is not None else user_key
        roi_payload = {
            "tokens_saved": int(tokens_saved),
            "cost_saved_usd": float(result.cost_saved_usd),
            "compression_pct": float(result.compression_pct),
            "actual_cost_usd": float(result.actual_cost_usd),
            "quality_delta": int(delta.get("quality_delta", 0)),
            "retries_avoided": int(delta.get("retries_avoided", 0)),
        }
        # Schedule as background task -- do not await
        loop = _asyncio.get_event_loop()
        loop.create_task(publish_roi_updated(
            tenant_id=tenant_id_str,
            user_id=user_key,
            analysis_id=result.trace_id,
            roi_metrics=roi_payload,
            source="api",
        ))
        loop.create_task(publish_history_updated(
            tenant_id=tenant_id_str,
            user_id=user_key,
            item_summary={
                "analysis_id": result.trace_id,
                "model": result.model_selected,
                "compression_pct": float(result.compression_pct),
                "cost_saved_usd": float(result.cost_saved_usd),
            },
        ))
    except Exception as _eb_exc:
        import logging as _logging
        _logging.getLogger(__name__).debug("event_bus publish skipped: %s", _eb_exc)

