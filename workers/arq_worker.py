from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any
from datetime import datetime, timezone

from domain.models import PromptRequest
from services.observability_trace_store import persist_trace_payload
from services.pipeline_service import PromptPipelineService
from services.queue_client import dead_letter_queue_key, get_queue_client
from services.task_queue import QUEUE_KEYS
from services.task_store import (
    append_job_event,
    is_job_cancellation_requested,
    mark_job_canceled,
    mark_job_completed,
    mark_job_failed,
    mark_job_running,
)
from shared_state import get_queue_redis_client
from database.models import AsyncSessionLocal
from database.service import DatabaseService
from governance_service import GovernanceService
from services.auth_service import resolve_local_user_id_from_sub
from services.tenant_context import bind_db_tenant_context, resolve_tenant_context
from services.trust_assurance import build_trust_assurance
from services.workflow_roi import build_pipeline_roi_audit
from services.cost_ledger_service import CostLedgerEntry, CostLedgerService, estimated_evaluation_cost_usd

logger = logging.getLogger(__name__)

WORKER_CONCURRENCY = int(os.getenv("V2_WORKER_CONCURRENCY", "8"))
WORKER_TIMEOUT_SECONDS = float(os.getenv("V2_WORKER_TIMEOUT_SECONDS", os.getenv("AGENT_RUN_TIMEOUT_SECONDS", "20")))
WORKER_QUEUE_BUFFER = int(os.getenv("V2_WORKER_BUFFER", "256"))
WORKER_MAX_RETRIES = int(os.getenv("V2_WORKER_MAX_RETRIES", "2"))
LEASE_HEARTBEAT_SECONDS = float(os.getenv("V2_QUEUE_LEASE_HEARTBEAT_SECONDS", "20"))
INFLIGHT_RECOVERY_INTERVAL_SECONDS = float(os.getenv("V2_INFLIGHT_RECOVERY_INTERVAL_SECONDS", "30"))

_pipeline_service = PromptPipelineService()


async def _cancel_reserved_cost_on_failure(job_payload: dict, org_id: int) -> None:
    """Cancel cost reservation when a job fails after enqueue.
    
    Called when worker fails after job is accepted into queue but before completion.
    Prevents budget loss due to worker crashes or processing failures.
    """
    request_payload = job_payload.get("request") or {}
    request_id = str(request_payload.get("request_id") or job_payload.get("job_id") or "")
    requested_by = job_payload.get("requested_by")
    
    if not request_id or not requested_by:
        return
    
    async with AsyncSessionLocal() as db:
        try:
            user_id = await resolve_local_user_id_from_sub(db, str(requested_by))
            governance = GovernanceService(db)
            await governance.cancel_reservation(
                request_id=request_id,
                user_id=user_id,
                organization_id=org_id,
            )
            logger.info(f"Cancelled cost reservation for failed job: request_id={request_id}, user_id={user_id}")
        except Exception:
            await db.rollback()
            logger.warning(f"Failed to cancel reserved cost for request_id={request_id}", exc_info=True)


async def _persist_result(job_payload: dict, result_payload: dict) -> None:
    request_payload = job_payload.get("request") or {}
    requested_by = job_payload.get("requested_by")
    organization_id = job_payload.get("org_id") or request_payload.get("organization_id")

    async with AsyncSessionLocal() as db:
        user_id = None
        if requested_by:
            user_id = await resolve_local_user_id_from_sub(db, str(requested_by))
        if requested_by and organization_id is not None:
            tenant = await resolve_tenant_context(
                db,
                subject=str(requested_by),
                requested_org_id=int(organization_id),
            )
            await bind_db_tenant_context(db, tenant)
        try:
            db_service = DatabaseService(db)
            await db_service.save_prompt_analysis(
                request_payload,
                result_payload,
                user_id=user_id,
                tenant_key=f"org:{organization_id}" if organization_id is not None else None,
                org_id=int(organization_id) if organization_id is not None else None,
            )

            if organization_id is not None:
                roi_trust = (result_payload.get("roi_audit") or {}).get("trust_signals") or {}
                workflow_profile_id = ((result_payload.get("workflow_profile") or {}).get("id") or "general")
                model_cost_usd = float(
                    ((result_payload.get("cost_estimate") or {}).get("service_usage") or {}).get("cost_usd") or 0.0
                )
                retry_count = int(job_payload.get("retry_count") or 0)
                retry_cost_usd = round(model_cost_usd * max(0, retry_count), 8)
                evaluation_cost_usd = estimated_evaluation_cost_usd()
                cache_hit = bool(result_payload.get("cache_hit"))

            if user_id is not None:
                governance = GovernanceService(db)
                cost = (result_payload.get("cost_estimate") or {}).get("service_usage") or {}
                await governance.consume_prompt(
                    user_id=user_id,
                    prompt_tokens=int(cost.get("prompt_tokens") or 0),
                    output_tokens=int(cost.get("completion_tokens") or 0),
                    cost_inr=float(cost.get("cost_inr") or 0.0),
                    organization_id=organization_id,
                    workflow_profile=workflow_profile_id if organization_id is not None else "general",
                    cache_hit=cache_hit if organization_id is not None else False,
                )
                cache_miss_impact_usd = 0.0 if cache_hit else model_cost_usd
                total_cost_usd = round(model_cost_usd + retry_cost_usd + evaluation_cost_usd, 8)
                request_id = str(result_payload.get("trace_id") or job_payload.get("job_id") or "")

                ledger = CostLedgerService(db)
                await ledger.record(
                    CostLedgerEntry(
                        request_id=request_id,
                        trace_id=str(result_payload.get("trace_id") or ""),
                        user_id=user_id,
                        organization_id=int(organization_id),
                        org_id=int(organization_id),
                        workflow_profile=workflow_profile_id,
                        task_status="success" if bool((result_payload.get("best_prompt") or "").strip()) else "failed",
                        model_cost_usd=model_cost_usd,
                        retry_cost_usd=retry_cost_usd,
                        evaluation_cost_usd=evaluation_cost_usd,
                        cache_miss_impact_usd=cache_miss_impact_usd,
                        total_cost_usd=total_cost_usd,
                        retry_count=retry_count,
                        fallback_used=bool(roi_trust.get("fallback_triggered")),
                        cache_hit=cache_hit,
                        failure_reason=None,
                        cost_breakdown={
                            "model_cost_usd": model_cost_usd,
                            "retry_cost_usd": retry_cost_usd,
                            "evaluation_cost_usd": evaluation_cost_usd,
                            "cache_miss_impact_usd": cache_miss_impact_usd,
                            "total_cost_usd": total_cost_usd,
                            "source": "worker_pipeline",
                        },
                    )
                )
        except Exception:
            await db.rollback()
            logger.warning("failed to persist v2 job result", exc_info=True)


def _build_prompt_request(payload: dict) -> PromptRequest:
    return PromptRequest(
        raw_prompt=payload.get("raw_prompt", ""),
        audience=payload.get("audience", ""),
        output_format=payload.get("output_format", ""),
        tone=payload.get("tone", ""),
        domain=payload.get("domain", ""),
        chatbot_name=payload.get("chatbot_name", "AI chatbot"),
        constraints=payload.get("constraints") or [],
        context_notes=payload.get("context_notes") or [],
        model_provider=payload.get("model_provider", "groq"),
        model_name=payload.get("model_name", "llama-3.1-8b-instant"),
        organization_id=payload.get("organization_id"),
        force_ui_requirements=bool(payload.get("force_ui_requirements", False)),
        target_mode=payload.get("target_mode", "auto"),
        bypass_cache=bool(payload.get("bypass_cache", False)),
        workflow_profile=payload.get("workflow_profile", "general"),
        deployment_mode=payload.get("deployment_mode", "optimized"),
        traffic_type=payload.get("traffic_type", "real"),
        baseline_provider=payload.get("baseline_provider", ""),
        baseline_model_name=payload.get("baseline_model_name", ""),
        enable_optimization=bool(payload.get("enable_optimization", False)),
    )


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _build_pipeline_trace_payload(
    request: PromptRequest,
    result_payload: dict[str, Any],
    trace_id: str,
    user_id: str | None,
    org_id: int | None,
) -> dict[str, Any]:
    timings = result_payload.get("timings") or {}
    analysis = result_payload.get("analysis") or {}
    debugger_report = result_payload.get("debugger_report") or {}
    mode_compliance = result_payload.get("mode_compliance") or {}
    scoring_engine = result_payload.get("scoring_engine") or {}
    compression_report = result_payload.get("compression_report") or {}
    cost_estimate = result_payload.get("cost_estimate") or {}
    service_usage = cost_estimate.get("service_usage") or {}
    roi_audit = result_payload.get("roi_audit") or build_pipeline_roi_audit(request, result_payload)
    trust_assurance = result_payload.get("trust_assurance") or {}
    delta = roi_audit.get("delta") or {}
    trust = roi_audit.get("trust_signals") or {}

    events: list[dict[str, Any]] = []

    def _append_event(phase: str, decision: str, duration_key: str, data: dict[str, Any]) -> None:
        duration_ms = int(float(timings.get(duration_key) or 0.0))
        events.append(
            {
                "timestamp": time.time(),
                "phase": phase,
                "decision": decision,
                "duration_ms": duration_ms,
                "data": data,
            }
        )

    _append_event(
        "analyze",
        f"task={analysis.get('task_type', 'unknown')}, complexity={analysis.get('complexity_level', 'unknown')}",
        "analyze_ms",
        {
            "task_type": analysis.get("task_type"),
            "complexity_level": analysis.get("complexity_level"),
            "workflow_profile": (roi_audit.get("workflow_profile") or {}).get("id", "general"),
        },
    )
    _append_event(
        "optimize",
        f"iterations={debugger_report.get('iterations', 0)}, load_tier={debugger_report.get('load_tier', 'normal')}",
        "optimize_ms",
        {
            "iterations": debugger_report.get("iterations"),
            "load_tier": debugger_report.get("load_tier"),
            "quality_gate_forced": debugger_report.get("quality_gate_forced"),
        },
    )
    _append_event(
        "evaluate",
        f"score={scoring_engine.get('total_score', 0)}, compliance={mode_compliance.get('compliance_score', 0)}",
        "evaluate_ms",
        {
            "total_score": scoring_engine.get("total_score"),
            "compliance_score": mode_compliance.get("compliance_score"),
            "quality_delta": delta.get("quality_delta"),
        },
    )
    _append_event(
        "record",
        f"cost=${float(service_usage.get('cost_usd') or cost_estimate.get('estimated_cost_usd') or 0.0):.6f}",
        "finalize_ms",
        {
            "cost_usd": float(service_usage.get("cost_usd") or cost_estimate.get("estimated_cost_usd") or 0.0),
            "tokens_saved": max(0, int(compression_report.get("tokens_before") or 0) - int(compression_report.get("tokens_after") or 0)),
            "proof_status": trust.get("proof_status", "weak"),
        },
    )

    total_duration_ms = int(float(timings.get("total_ms") or sum(event["duration_ms"] for event in events) or 0.0))
    return {
        "trace_id": trace_id,
        "user_id": str(user_id or "anonymous"),
        "org_id": org_id,
        "created_at": time.time(),
        "workflow_profile": roi_audit.get("workflow_profile") or {"id": getattr(request, "workflow_profile", "general")},
        "deployment_mode": roi_audit.get("deployment_mode", getattr(request, "deployment_mode", "optimized") or "optimized"),
        "events": events,
        "summary": {
            "total_duration_ms": total_duration_ms,
            "phases": [event["phase"] for event in events],
            "model_selected": (result_payload.get("model_info") or {}).get("model", request.model_name),
            "cost_usd": float(service_usage.get("cost_usd") or cost_estimate.get("estimated_cost_usd") or 0.0),
            "baseline_cost_usd": float((roi_audit.get("baseline") or {}).get("estimated_cost_usd", 0.0)),
            "quality_delta": int(delta.get("quality_delta", 0)),
            "proof_status": trust.get("proof_status", "weak"),
        },
        "cost_usd": float(service_usage.get("cost_usd") or cost_estimate.get("estimated_cost_usd") or 0.0),
        "tokens_saved": max(0, int(compression_report.get("tokens_before") or 0) - int(compression_report.get("tokens_after") or 0)),
        "model": (result_payload.get("model_info") or {}).get("model", request.model_name),
        "compression_pct": float(compression_report.get("reduction_pct") or 0.0),
        "roi_audit": roi_audit,
        "trust_assurance": trust_assurance,
        "traffic_type": request.traffic_type or "real",
    }


async def process_v2_job(job_payload: dict) -> dict[str, Any]:
    job_id = str(job_payload.get("job_id") or "")
    if not job_id:
        return {"success": False, "retryable": False, "error": "missing_job_id"}
    org_id = int(job_payload.get("org_id") or (job_payload.get("request") or {}).get("organization_id") or 0)
    if org_id <= 0:
        return {"success": False, "retryable": False, "error": "missing_org_id"}

    await mark_job_running(job_id, org_id)
    request_payload = job_payload.get("request") or {}
    request_payload["job_id"] = job_id
    created_at_raw = job_payload.get("created_at")
    created_at = time.time()
    try:
        if isinstance(created_at_raw, (int, float)):
            created_at = float(created_at_raw)
        elif isinstance(created_at_raw, str) and created_at_raw:
            if "T" in created_at_raw:
                from datetime import datetime

                created_at = datetime.fromisoformat(created_at_raw.replace("Z", "+00:00")).timestamp()
            else:
                created_at = float(created_at_raw)
    except Exception:
        created_at = time.time()
    queue_wait_ms = max(0.0, (time.time() - created_at) * 1000.0)

    emitted_stream = False
    try:
        if await is_job_cancellation_requested(job_id, org_id):
            await mark_job_canceled(job_id, org_id)
            return {"success": False, "retryable": False, "error": "job_canceled"}

        request = _build_prompt_request(request_payload)
        load_tier = str(request_payload.get("load_tier") or "normal").lower()
        if load_tier not in {"normal", "degraded", "overloaded"}:
            load_tier = "normal"

        # v2.4.0 FIX-2B: Propagate trace_id and request_id into worker context for distributed tracing
        trace_id = str(request_payload.get("trace_id") or job_payload.get("correlation_id") or f"job-{job_id}")
        request_id = str(request_payload.get("request_id") or trace_id)
        try:
            from services.trace_context import set_trace_id, set_request_id
            set_trace_id(trace_id)
            set_request_id(request_id)
        except Exception:
            pass  # trace context is optional

        result_payload = await asyncio.wait_for(
            _pipeline_service.execute(request, load_tier=load_tier),
            timeout=WORKER_TIMEOUT_SECONDS,
        )
        trace_id = str(request_payload.get("trace_id") or job_payload.get("correlation_id") or f"job-{job_id}")
        result_payload["trace_id"] = trace_id
        result_payload["raw_prompt"] = request.raw_prompt
        result_payload["created_at"] = result_payload.get("created_at") or _utcnow_iso()
        result_payload["workflow_profile"] = {"id": request.workflow_profile or "general"}
        result_payload["deployment_mode"] = request.deployment_mode or "optimized"
        roi_audit = build_pipeline_roi_audit(request, result_payload)
        result_payload["workflow_profile"] = roi_audit.get("workflow_profile")
        result_payload["deployment_mode"] = roi_audit.get("deployment_mode")
        result_payload["roi_audit"] = roi_audit
        trust_assurance = await build_trust_assurance(
            prompt_request=request,
            roi_audit=roi_audit,
            user_id=str(job_payload.get("requested_by")) if job_payload.get("requested_by") is not None else None,
            org_id=org_id,
        )
        result_payload["trust_assurance"] = trust_assurance
        for key in ("result", "roi", "confidence", "regression", "deployment", "workflow", "report"):
            result_payload[key] = trust_assurance.get(key)
        result_payload["roi_metrics"] = {
            "tokens_saved": max(
                0,
                int((result_payload.get("compression_report") or {}).get("tokens_before") or 0)
                - int((result_payload.get("compression_report") or {}).get("tokens_after") or 0),
            ),
            "cost_saved_usd": float((roi_audit.get("delta") or {}).get("cost_saved_usd", 0.0)),
            "compression_pct": float((roi_audit.get("delta") or {}).get("compression_pct", 0.0)),
            "actual_cost_usd": float(((result_payload.get("cost_estimate") or {}).get("service_usage") or {}).get("cost_usd") or 0.0),
            "quality_delta": int((roi_audit.get("delta") or {}).get("quality_delta", 0)),
            "control_plane_overhead_ms": int((roi_audit.get("delta") or {}).get("control_plane_overhead_ms", 0)),
        }

        if await is_job_cancellation_requested(job_id, org_id):
            await mark_job_canceled(job_id, org_id)
            return {"success": False, "retryable": False, "error": "job_canceled"}

        analysis = result_payload.get("analysis") or {}
        await append_job_event(
            job_id,
            org_id,
            {
                "type": "analysis",
                "status": "running",
                "analysis": analysis,
                "mode_compliance": result_payload.get("mode_compliance"),
                "predictability_report": result_payload.get("predictability_report"),
                "compression_report": result_payload.get("compression_report"),
            },
        )
        emitted_stream = True

        best_prompt = result_payload.get("best_prompt") or ""
        chunk_size = int(os.getenv("V2_STREAM_CHUNK_SIZE", "200"))
        seq = 0
        for start in range(0, len(best_prompt), chunk_size):
            if await is_job_cancellation_requested(job_id, org_id):
                await mark_job_canceled(job_id, org_id)
                return {"success": False, "retryable": False, "error": "job_canceled"}
            delta = best_prompt[start : start + chunk_size]
            await append_job_event(job_id, org_id, {"type": "chunk", "status": "running", "seq": seq, "delta": delta})
            seq += 1

        await persist_trace_payload(
            _build_pipeline_trace_payload(request, result_payload, trace_id, job_payload.get("requested_by"), org_id),
            job_payload.get("requested_by"),
            org_id,
        )
        await _persist_result(job_payload, result_payload)
        await mark_job_completed(job_id, org_id, result_payload)
        await _record_worker_latency_ms(result_payload.get("timings", {}).get("total_ms"))
        await _record_queue_wait_ms(queue_wait_ms)
        return {"success": True, "retryable": False, "error": ""}
    except asyncio.TimeoutError:
        logger.warning("v2 job timed out: %s", job_id)
        # Cancel the reserved cost on timeout to prevent budget loss
        await _cancel_reserved_cost_on_failure(job_payload, org_id)
        return {"success": False, "retryable": not emitted_stream, "error": "job_timeout"}
    except Exception as exc:
        logger.exception("v2 job failed: %s", job_id)
        # Cancel the reserved cost on failure
        await _cancel_reserved_cost_on_failure(job_payload, org_id)
        if emitted_stream:
            await mark_job_failed(job_id, org_id, str(exc))
            return {"success": False, "retryable": False, "error": str(exc)}
        return {"success": False, "retryable": True, "error": str(exc)}


async def _record_worker_latency_ms(latency_ms) -> None:
    if latency_ms is None:
        return
    client = get_queue_redis_client()
    if not client:
        return
    try:
        prev_raw = await client.get("v2:metrics:worker_p95_ms")
        prev = float(prev_raw or 0.0)
        curr = float(latency_ms)
        ewma = curr if prev <= 0 else (prev * 0.85 + curr * 0.15)
        await client.set("v2:metrics:worker_p95_ms", f"{ewma:.2f}", ex=300)
    except Exception:
        return


async def _record_queue_wait_ms(wait_ms) -> None:
    client = get_queue_redis_client()
    if not client:
        return
    try:
        prev_raw = await client.get("v2:metrics:queue_wait_ms")
        prev = float(prev_raw or 0.0)
        curr = float(wait_ms or 0.0)
        ewma = curr if prev <= 0 else (prev * 0.85 + curr * 0.15)
        await client.set("v2:metrics:queue_wait_ms", f"{ewma:.2f}", ex=300)
    except Exception:
        return


async def _lease_heartbeat(queue_client, queue_key: str, lease_token: str, stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        await asyncio.sleep(max(1.0, LEASE_HEARTBEAT_SECONDS))
        if stop_event.is_set():
            break
        try:
            await queue_client.renew_lease(queue_key, lease_token)
        except Exception:
            logger.warning("failed to renew inflight lease", exc_info=True)


async def _worker_loop(internal_queue: asyncio.Queue, queue_client):
    while True:
        queue_key, lease_token, payload = await internal_queue.get()
        heartbeat_stop = asyncio.Event()
        heartbeat_task = asyncio.create_task(_lease_heartbeat(queue_client, queue_key, lease_token, heartbeat_stop))
        try:
            outcome = await process_v2_job(payload)
            org_id = int(payload.get("org_id") or 0)

            if not outcome.get("success") and outcome.get("retryable"):
                job_id = str(payload.get("job_id") or "")
                attempt = int(payload.get("_attempt") or 0)
                if attempt < WORKER_MAX_RETRIES:
                    retry_payload = dict(payload)
                    retry_payload["_attempt"] = attempt + 1
                    retry_payload["_last_error"] = outcome.get("error") or "retryable_failure"
                    retry_payload["_last_retry_ts"] = time.time()
                    if org_id > 0:
                        await append_job_event(
                            job_id,
                            org_id,
                            {
                                "type": "status",
                                "status": "retrying",
                                "attempt": attempt + 1,
                                "max_retries": WORKER_MAX_RETRIES,
                                "error": retry_payload["_last_error"],
                            },
                        )
                    await queue_client.push(queue_key, json.dumps(retry_payload))
                else:
                    error = outcome.get("error") or "retry_limit_exceeded"
                    dlq_payload = dict(payload)
                    dlq_payload["_dlq_reason"] = error
                    dlq_payload["_failed_at"] = time.time()
                    dlq_payload["_attempt"] = attempt
                    await queue_client.push(dead_letter_queue_key(queue_key), json.dumps(dlq_payload))
                    if job_id and org_id > 0:
                        await mark_job_failed(job_id, org_id, error)
        finally:
            heartbeat_stop.set()
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)
            try:
                await queue_client.ack(queue_key, lease_token)
            except Exception:
                logger.warning("failed to ack inflight job", exc_info=True)
            internal_queue.task_done()


async def poll_forever(queue_name: str) -> None:
    client = get_queue_redis_client()
    queue_client = get_queue_client()
    if not client:
        raise RuntimeError("Redis is not available for worker polling")

    queue_keys = QUEUE_KEYS[queue_name]
    logger.info("Starting v2 queue poller for lane=%s shards=%s", queue_name, len(queue_keys))

    recovered = await queue_client.recover_inflight(queue_keys)
    if recovered:
        logger.warning("Recovered %s inflight jobs for lane=%s", recovered, queue_name)

    internal_queue: asyncio.Queue = asyncio.Queue(maxsize=WORKER_QUEUE_BUFFER)
    workers = [asyncio.create_task(_worker_loop(internal_queue, queue_client)) for _ in range(max(1, WORKER_CONCURRENCY))]
    last_expired_recovery = 0.0

    try:
        while True:
            now = time.time()
            if now - last_expired_recovery >= INFLIGHT_RECOVERY_INTERVAL_SECONDS:
                last_expired_recovery = now
                recovered_expired = await queue_client.recover_expired_inflight(queue_keys)
                if recovered_expired:
                    logger.warning("Recovered %s expired inflight jobs for lane=%s", recovered_expired, queue_name)

            if internal_queue.full():
                await asyncio.sleep(0.01)
                continue

            reserved = await queue_client.reserve(queue_keys, timeout=5)
            if not reserved:
                await asyncio.sleep(0.02)
                continue

            queue_key, raw, lease_token = reserved
            try:
                payload = json.loads(raw)
            except Exception:
                logger.warning("dropping invalid queue payload", exc_info=True)
                await queue_client.ack(queue_key, lease_token)
                continue

            await internal_queue.put((queue_key, lease_token, payload))
    finally:
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)


async def run_worker(queue_name: str = "fast") -> None:
    await poll_forever(queue_name)


if __name__ == "__main__":
    import sys

    selected_queue = sys.argv[1] if len(sys.argv) > 1 else "fast"
    asyncio.run(run_worker(selected_queue))
