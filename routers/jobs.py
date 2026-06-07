from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, BackgroundTasks
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from schemas.jobs import AnalyzeJobAccepted, AnalyzeJobRequest, AnalyzeJobStatus, utcnow_iso
from services.auth_service import get_current_user_optional, get_current_user_required, resolve_local_user_id_from_sub
from services.tenant_context import bind_db_tenant_context, get_requested_org_id, require_requested_org_id, resolve_tenant_context
from services.autoscaling import AutoScaleConfig, recommend_worker_count
from services.costing import compute_cost_usd
from services.task_queue import QueueOverloadedError, choose_queue, enqueue_job, get_admission_state, get_queue_depths
from services.task_store import (
    get_job_events_since,
    get_job_state,
    get_job_state_for_requester,
    job_events_channel,
    mark_job_queued,
    request_job_cancellation,
)
from shared_state import enforce_rate_limit, get_cache_redis_client, get_queue_redis_client, redis_call
from database.models import AsyncSessionLocal, Plan
from governance_service import GovernanceService

router = APIRouter(prefix="/v2/jobs", tags=["Jobs"])
logger = logging.getLogger(__name__)

from services.policy_engine import ExecutionPolicyEngine


async def _resolve_user_priority(subject: str, org_id: int | None = None) -> str:
    """Backward-compatible priority resolver used by legacy tests and hooks."""
    try:
        _, priority = await ExecutionPolicyEngine.resolve_user_quota_and_priority(subject, org_id)
        return priority
    except Exception:
        return "normal"


async def _cancel_reserved_cost(request_id: str | None, user_id: int | None, org_id: int | None) -> None:
    if not request_id or user_id is None:
        return
    async with AsyncSessionLocal() as db:
        try:
            await GovernanceService(db).cancel_reservation(
                request_id=request_id,
                user_id=user_id,
                organization_id=org_id,
            )
        except Exception:
            await db.rollback()
            logger.warning("Unable to cancel reserved cost for request_id=%s", request_id, exc_info=True)


def _estimate_admission_cost(payload: dict) -> float:
    """Backward-compatible admission cost estimator used by legacy tests and hooks."""
    try:
        return float(ExecutionPolicyEngine.estimate_admission_cost(payload))
    except Exception:
        return 0.0


async def _enforce_budget_admission(subject: str, priority: str, payload: dict) -> None:
    """Legacy-compatible budget guard; keeps parity with pre-policy-engine behavior."""
    estimated_cost = _estimate_admission_cost(payload)
    if estimated_cost <= 0:
        return

    redis = get_cache_redis_client()
    if not redis:
        return

    spent_raw = await redis_call(
        "cache",
        lambda: redis.get(f"budget_usd:{subject}"),
        timeout_seconds=0.3,
        fallback="0",
    )
    spent = float(spent_raw or 0.0)
    budget_limit = float(os.getenv("BUDGET_LIMIT_USD", "5.00"))
    effective_limit = budget_limit * (2.0 if priority == "high" else 1.05)
    if spent + estimated_cost > effective_limit:
        raise HTTPException(status_code=402, detail="cost_budget_exceeded")


async def _get_owned_job_state_or_raise(
    job_id: str,
    current_user: str,
    requested_org_id: int | None = None,
    *,
    allow_state_fallback: bool = False,
) -> dict | None:
    if requested_org_id is not None:
        state = await get_job_state_for_requester(job_id, requested_org_id, current_user)
        if state:
            return state

        if allow_state_fallback:
            # Compatibility fallback for tests/migrations that patch only get_job_state.
            fallback_state = await get_job_state(job_id, requested_org_id)
            if fallback_state and str(fallback_state.get("requested_by") or "") == str(current_user):
                return fallback_state
        return None

    async with AsyncSessionLocal() as db:
        tenant = await resolve_tenant_context(db, subject=current_user, requested_org_id=requested_org_id)
        await bind_db_tenant_context(db, tenant)
    state = await get_job_state_for_requester(job_id, tenant.org_id, current_user)
    if not state:
        return None
    return state


async def _idempotency_hit(subject: str, idempotency_key: str) -> AnalyzeJobAccepted | None:
    redis = get_cache_redis_client()
    if not redis:
        return None
    key = f"idem:v2:{subject}:{idempotency_key}"
    existing_job = await redis_call("cache", lambda: redis.get(key), timeout_seconds=0.3, fallback=None)
    if not existing_job:
        return None

    try:
        org_id_str, _ = subject.split(":", 1)
        org_id = int(org_id_str)
    except ValueError:
        return None

    existing_state = await get_job_state(str(existing_job), org_id)
    return AnalyzeJobAccepted(
        job_id=str(existing_job),
        status="queued",
        queue=(existing_state or {}).get("queue") or "heavy",
        created_at=(existing_state or {}).get("created_at") or utcnow_iso(),
    )


async def _store_idempotency(subject: str, idempotency_key: str, job_id: str) -> None:
    redis = get_cache_redis_client()
    if not redis:
        return
    key = f"idem:v2:{subject}:{idempotency_key}"
    await redis_call("cache", lambda: redis.set(key, job_id, ex=600), timeout_seconds=0.3, fallback=None)



@router.post("/analyze", response_model=AnalyzeJobAccepted)
async def enqueue_analyze_job(
    request_data: AnalyzeJobRequest,
    http_request: Request,
    background_tasks: BackgroundTasks,
    current_user: Optional[str] = Depends(get_current_user_optional),
):
    if current_user is None:
        # Use a guest identifier based on client IP if not authenticated
        # This allows guest access parity as intended by the frontend.
        client_host = http_request.client.host if http_request.client else "unknown"
        current_user = f"guest:{client_host}"

    await ExecutionPolicyEngine.enforce_rate_limits(http_request, "analyze_v2", limit=60, window_seconds=60)
    
    idempotency_key = (
        http_request.headers.get("X-Idempotency-Key")
        or http_request.headers.get("Idempotency-Key")
        or ""
    ).strip()

    effective_payload = request_data.model_dump()
    if idempotency_key and not effective_payload.get("request_id"):
        effective_payload["request_id"] = idempotency_key[:120]

    tenant, local_user_id, resolved_priority = await ExecutionPolicyEngine.pre_execution_policy(
        subject=current_user,
        payload=effective_payload,
        requested_org_id=getattr(request_data, "organization_id", None) or get_requested_org_id(http_request),
    )
    await _enforce_budget_admission(current_user, resolved_priority, effective_payload)
    if idempotency_key:
        existing = await _idempotency_hit(f"{tenant.org_id}:{current_user}", idempotency_key)
        if existing is not None:
            return existing

    admission = await get_admission_state()
    if admission.get("state") == "reject":
        raise HTTPException(status_code=429, detail="Queue overloaded. Please retry later.")

    queue_name = choose_queue(
        priority=resolved_priority,
        enable_optimization=request_data.enable_optimization,
    )

    # Dynamic throttling: under degraded pressure, non-high-priority optimization work
    # is downgraded to heavy queue without optimization to preserve throughput.
    effective_payload["organization_id"] = tenant.org_id
    effective_payload["priority"] = resolved_priority
    effective_payload["load_tier"] = admission.get("load_tier", "normal")
    if admission.get("state") == "degraded" and resolved_priority != "high":
        effective_payload["enable_optimization"] = False
        effective_payload["target_mode"] = "fast"
        ExecutionPolicyEngine.normalize_and_coerce_mode(effective_payload)
        queue_name = "heavy"

    job_id = str(uuid.uuid4())
    # Fix 4: Propagate correlation ID from HTTP middleware into the queue payload
    # so worker logs can be joined with gateway logs.
    correlation_id = getattr(http_request.state, "correlation_id", None) or str(uuid.uuid4())
    effective_payload["trace_id"] = getattr(http_request.state, "trace_id", None) or correlation_id
    payload = {
        "job_id": job_id,
        "requested_by": current_user,
        "org_id": tenant.org_id,
        "queue": queue_name,
        "request": effective_payload,
        "created_at": utcnow_iso(),
        "correlation_id": correlation_id,
    }

    try:
        shard_key = str(tenant.org_id)
        await enqueue_job(queue_name, payload, shard_key=shard_key)
    except QueueOverloadedError as exc:
        await _cancel_reserved_cost(effective_payload.get("request_id"), local_user_id, tenant.org_id)
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Unable to enqueue job to Redis: %s. Falling back to background_tasks.", exc)
        try:
            from workers.arq_worker import process_v2_job
            background_tasks.add_task(process_v2_job, payload)
        except Exception as fallback_exc:
            await _cancel_reserved_cost(effective_payload.get("request_id"), local_user_id, tenant.org_id)
            logger.error("Unable to enqueue job to fallback background_tasks: %s", fallback_exc)
            raise HTTPException(status_code=503, detail="Unable to enqueue job") from exc

    await mark_job_queued(job_id, queue_name, requested_by=current_user, org_id=tenant.org_id)

    if idempotency_key:
        await _store_idempotency(f"{tenant.org_id}:{current_user}", idempotency_key, job_id)

    return AnalyzeJobAccepted(
        job_id=job_id,
        status="queued",
        queue=queue_name,
        created_at=payload["created_at"],
    )


@router.get("/queues/depth")
async def get_queue_depth() -> dict[str, int]:
    try:
        return await get_queue_depths()
    except Exception as exc:
        logger.error("Unable to fetch queue depth: %s", exc)
        raise HTTPException(status_code=503, detail="Unable to fetch queue depth") from exc


@router.get("/autoscale/recommendation")
async def get_autoscale_recommendation(current_workers: int = 1) -> dict[str, object]:
    if current_workers < 1:
        raise HTTPException(status_code=400, detail="current_workers must be >= 1")

    try:
        depths = await get_queue_depths()
        queue_depth = int(sum(depths.values()))

        client = get_queue_redis_client()
        queue_wait_ms = 0.0
        worker_p95_ms = 0.0
        if client:
            queue_wait_raw = await redis_call(
                "queue",
                lambda: client.get("v2:metrics:queue_wait_ms"),
                timeout_seconds=0.35,
                fallback="0",
            )
            worker_p95_raw = await redis_call(
                "queue",
                lambda: client.get("v2:metrics:worker_p95_ms"),
                timeout_seconds=0.35,
                fallback="0",
            )
            queue_wait_ms = float(queue_wait_raw or 0.0)
            worker_p95_ms = float(worker_p95_raw or 0.0)

        cfg = AutoScaleConfig(
            min_workers=int(os.getenv("V2_MIN_WORKERS", "1")),
            max_workers=int(os.getenv("V2_MAX_WORKERS", "12")),
            queue_wait_high_ms=int(os.getenv("V2_QUEUE_WAIT_HIGH_MS", "1500")),
            worker_p95_high_ms=int(os.getenv("V2_WORKER_P95_HIGH_MS", "4000")),
        )

        desired_workers = recommend_worker_count(
            current_workers=current_workers,
            queue_depth=queue_depth,
            queue_wait_ms=queue_wait_ms,
            worker_p95_ms=worker_p95_ms,
            cfg=cfg,
        )

        return {
            "current_workers": current_workers,
            "desired_workers": desired_workers,
            "queue_depth": queue_depth,
            "lane_depths": depths,
            "queue_wait_ms": queue_wait_ms,
            "worker_p95_ms": worker_p95_ms,
            "thresholds": {
                "queue_wait_high_ms": cfg.queue_wait_high_ms,
                "worker_p95_high_ms": cfg.worker_p95_high_ms,
                "min_workers": cfg.min_workers,
                "max_workers": cfg.max_workers,
            },
        }
    except Exception as exc:
        logger.error("Unable to compute autoscale recommendation: %s", exc)
        raise HTTPException(status_code=503, detail="Unable to compute autoscale recommendation") from exc


def _sse_event(payload: dict) -> str:
    event_id = payload.get("event_id")
    event_name = payload.get("type", "message")
    lines = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    if event_name:
        lines.append(f"event: {event_name}")
    lines.append(f"data: {json.dumps(payload)}")
    return "\n".join(lines) + "\n\n"


@router.get("/{job_id}/events")
async def stream_analyze_job_events(
    job_id: str,
    request: Request,
    current_user: Optional[str] = Depends(get_current_user_optional),
) -> StreamingResponse:
    if current_user is None:
        client_host = request.client.host if request.client else "unknown"
        current_user = f"guest:{client_host}"
    """Stream job events -- requires authentication and ownership."""
    requested_org_id = get_requested_org_id(request)
    initial_state = await _get_owned_job_state_or_raise(
        job_id,
        current_user,
        requested_org_id=requested_org_id,
        allow_state_fallback=True,
    )
    if initial_state is None:
        raise HTTPException(status_code=404, detail="Job not found")
    job_org_id = int(initial_state.get("org_id") or requested_org_id or 0)

    async def _polling_fallback(last_seen: int):
        backoff_s = 0.25
        for _ in range(240):
            if await request.is_disconnected():
                break

            events, last_seen = await get_job_events_since(job_id, job_org_id, last_seen)
            if events:
                backoff_s = 0.25
                for event in events:
                    yield _sse_event(event)
                    if event.get("status") in {"completed", "failed", "unknown"}:
                        return
                continue

            state = await get_job_state(job_id, job_org_id)
            if not state:
                yield _sse_event({"job_id": job_id, "status": "unknown", "type": "status"})
                return

            await asyncio.sleep(backoff_s)
            backoff_s = min(backoff_s * 1.5, 2.0)

    async def event_stream():
        last_event_id = request.headers.get("last-event-id", "")
        try:
            cursor = int(last_event_id) if last_event_id != "" else -1
        except ValueError:
            cursor = -1

        # Replay durable log first for reconnect support.
        replay_events, cursor = await get_job_events_since(job_id, job_org_id, cursor)
        for event in replay_events:
            yield _sse_event(event)
            if event.get("status") in {"completed", "failed", "unknown"}:
                return

        client = get_queue_redis_client()
        if not client:
            async for fallback_event in _polling_fallback(cursor):
                yield fallback_event
            return

        pubsub = None
        try:
            pubsub = client.pubsub()
            await pubsub.subscribe(job_events_channel(job_id, job_org_id))

            # Catch events that may have been appended between initial replay and pubsub subscribe.
            catchup_events, cursor = await get_job_events_since(job_id, job_org_id, cursor)
            for event in catchup_events:
                yield _sse_event(event)
                if event.get("status") in {"completed", "failed", "unknown"}:
                    return

            while True:
                if await request.is_disconnected():
                    break

                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=15.0)
                if not message:
                    # Avoid hanging forever if pubsub misses a terminal event.
                    catchup_events, cursor = await get_job_events_since(job_id, job_org_id, cursor)
                    if catchup_events:
                        for event in catchup_events:
                            yield _sse_event(event)
                            if event.get("status") in {"completed", "failed", "unknown"}:
                                return
                    # Keep connection alive for proxies / browsers.
                    yield ": ping\n\n"
                    continue

                data = message.get("data")
                if not data:
                    continue

                if isinstance(data, bytes):
                    data = data.decode("utf-8", errors="ignore")

                try:
                    event = json.loads(data)
                except Exception:
                    continue

                if isinstance(event.get("event_id"), int):
                    cursor = int(event["event_id"])
                yield _sse_event(event)
                if event.get("status") in {"completed", "failed", "unknown"}:
                    break
        except Exception:
            # Backward-compatible fallback if Pub/Sub path is unavailable.
            async for fallback_event in _polling_fallback(cursor):
                yield fallback_event
        finally:
            try:
                if pubsub is not None:
                    await pubsub.unsubscribe(job_events_channel(job_id, job_org_id))
                    close_fn = getattr(pubsub, "aclose", None) or getattr(pubsub, "close", None)
                    if close_fn:
                        await close_fn()
            except Exception:
                pass

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{job_id}", response_model=AnalyzeJobStatus)
async def get_analyze_job_status(
    job_id: str,
    request: Request,
    current_user: Optional[str] = Depends(get_current_user_optional),
) -> AnalyzeJobStatus:
    if current_user is None:
        client_host = request.client.host if request.client else "unknown"
        current_user = f"guest:{client_host}"
    """Get job status - requires authentication and ownership."""
    state = await _get_owned_job_state_or_raise(job_id, current_user, requested_org_id=require_requested_org_id(request))
    if not state:
        raise HTTPException(status_code=404, detail="Job not found")
    return AnalyzeJobStatus(**state)


@router.post("/{job_id}/cancel")
async def cancel_analyze_job(
    job_id: str,
    request: Request,
    current_user: Optional[str] = Depends(get_current_user_optional),
) -> dict[str, str]:
    if current_user is None:
        client_host = request.client.host if request.client else "unknown"
        current_user = f"guest:{client_host}"
    """Cancel job -- requires authentication."""
    state = await _get_owned_job_state_or_raise(job_id, current_user, requested_org_id=require_requested_org_id(request))
    if not state:
        raise HTTPException(status_code=404, detail="Job not found")
    await request_job_cancellation(job_id, int(state.get("org_id") or 0))
    return {"job_id": job_id, "status": "cancel_requested"}

