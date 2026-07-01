"""WebSocket handlers and streaming helpers for the prompts router."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any, Optional

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from services.observability import get_or_create_counter
from services.analyzer import HeuristicPromptAnalyzer
from services.task_queue import QueueOverloadedError, choose_queue, enqueue_job
from services.task_store import mark_job_queued
from services.websocket_auth import (
    enforce_websocket_auth_replay_safety,
    enforce_websocket_connection_rate,
    get_websocket_trace_id,
    negotiate_websocket_auth,
    record_ws_negotiation,
    reject_websocket_auth,
)

import shared_state
from shared_state import PromptAnalysisRequest

from ._input import (
    _allow_loadtest_ws_bypass,
    _build_prompt_request_from_analysis_request,
    _normalize_target_mode,
)
from ._auth import _subject_from_token
from ._loadtest import _build_fast_loadtest_result

logger = logging.getLogger(__name__)

WS_MESSAGES_SENT_TOTAL = get_or_create_counter("ws_messages_sent_total", "Total WS messages sent")
WS_DISCONNECTS_TOTAL = get_or_create_counter("ws_disconnects_total", "Total WS disconnects", ["code"])


def _build_stream_analysis_event(result: dict[str, Any]) -> dict[str, Any]:
    analysis = result.get("analysis", {}) or {}
    complexity = str(analysis.get("complexity_level") or "basic")
    return {
        "type": "analysis",
        "task_type": analysis.get("task_type", "unknown"),
        "complexity_level": complexity,
        "level_badge": HeuristicPromptAnalyzer.LEVEL_BADGE.get(complexity, ""),
        "level_label": HeuristicPromptAnalyzer.LEVEL_LABEL.get(complexity, complexity.title()),
        "suggested_mode": HeuristicPromptAnalyzer.LEVEL_SUGGESTED_MODE.get(
            complexity,
            (result.get("mode_compliance", {}) or {}).get("mode_effective", "auto"),
        ),
        "mode_compliance": result.get("mode_compliance", {}) or {},
        "compression_report": result.get("compression_report", {}) or {},
        "predictability_report": result.get("predictability_report", {}) or {},
        "analysis": analysis,
    }


def _build_stream_done_event(result: dict[str, Any]) -> dict[str, Any]:
    analysis = result.get("analysis", {}) or {}
    return {
        "type": "done",
        "task_type": analysis.get("task_type", "unknown"),
        "mode_compliance": result.get("mode_compliance", {}) or {},
        "compression_report": result.get("compression_report", {}) or {},
        "predictability_report": result.get("predictability_report", {}) or {},
        "debugger_report": result.get("debugger_report", {}) or {},
        "analysis": analysis,
    }


async def _ws_send_json(websocket: WebSocket, payload: dict[str, Any]) -> None:
    await websocket.send_json(payload)
    WS_MESSAGES_SENT_TOTAL.inc()


async def _stream_result_over_websocket(websocket: WebSocket, result: dict[str, Any]) -> None:
    await _ws_send_json(websocket, _build_stream_analysis_event(result))

    best_prompt = result.get("best_prompt", "") or ""
    chunk_size = 180
    if best_prompt:
        for start in range(0, len(best_prompt), chunk_size):
            await _ws_send_json(websocket, {"type": "chunk", "delta": best_prompt[start : start + chunk_size]})
            await asyncio.sleep(0)

    await _ws_send_json(websocket, _build_stream_done_event(result))
    await websocket.close(code=1000)


async def _relay_queued_job_stream(websocket: WebSocket, job_id: str, token_exp: Optional[float] = None) -> None:
    async_redis = shared_state.get_pubsub_redis_client()
    if not async_redis:
        await _ws_send_json(websocket, {"type": "error", "message": "Redis unavailable"})
        await websocket.close(code=1011)
        return

    pubsub = None
    channel_name = f"prompt_events:{job_id}"
    try:
        await _ws_send_json(websocket, {"type": "accepted", "status": "accepted", "job_id": job_id})

        inflight_text = await async_redis.get(f"inflight_text:{job_id}")
        if inflight_text:
            await _ws_send_json(websocket, {"type": "chunk", "delta": inflight_text})

        pubsub = async_redis.pubsub()
        await pubsub.subscribe(channel_name)

        async def _pubsub_reader():
            try:
                async for message in pubsub.listen():
                    if message['type'] not in ['message', 'pmessage']:
                        continue
                    data = json.loads(message.get("data") or "{}")
                    WS_MESSAGES_SENT_TOTAL.inc()
                    if data.get("status") == "error" or data.get("type") == "error":
                        await websocket.send_json({"type": "error", "message": data.get("message") or "Job failed"})
                        await websocket.close(code=1011)
                        return
                    if data.get("type") == "chunk":
                        await websocket.send_json({"type": "chunk", "delta": data.get("delta", "")})
                    elif data.get("type") == "done":
                        stream_analysis = data.get("analysis", {}) or {}
                        await websocket.send_json({
                            "type": "done",
                            "task_type": stream_analysis.get("task_type", "unknown"),
                            "mode_compliance": data.get("mode_compliance", {}),
                            "compression_report": data.get("compression_report", {}),
                            "predictability_report": data.get("predictability_report", {}),
                            "debugger_report": data.get("debugger_report", {}),
                            "analysis": stream_analysis,
                        })
                        await websocket.close(code=1000)
                        return
            except asyncio.CancelledError:
                pass
            except Exception as read_ex:
                logger.error(f"WS pubsub reader error: {read_ex}")

        _message_times: list[float] = []
        async def _disconnect_watcher():
            try:
                while True:
                    await websocket.receive_text()
                    now = time.time()
                    _message_times.append(now)
                    _message_times[:] = [t for t in _message_times if now - t <= 3.0]
                    if len(_message_times) > 15:
                        logger.warning("ws_inline: message flood detected")
                        await websocket.close(code=1008, reason="message_flood_detected")
                        return
            except (WebSocketDisconnect, asyncio.CancelledError):
                pass

        conn_start_time = time.time()
        max_conn_lifetime = 14400.0  # 4 hours

        async def _expiry_watchdog():
            try:
                while True:
                    await asyncio.sleep(5.0)
                    now = time.time()
                    if now - conn_start_time > max_conn_lifetime:
                        logger.warning("ws_inline: connection expired")
                        await websocket.close(code=1008, reason="connection_expired")
                        return
                    if token_exp and now > token_exp:
                        logger.warning("ws_inline: token expired")
                        await websocket.close(code=1008, reason="token_expired")
                        return
            except asyncio.CancelledError:
                pass

        reader_task = asyncio.create_task(_pubsub_reader())
        watcher_task = asyncio.create_task(_disconnect_watcher())
        expiry_task = asyncio.create_task(_expiry_watchdog())

        done, pending = await asyncio.wait(
            {reader_task, watcher_task, expiry_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        for task in done:
            exc = task.exception()
            if exc and task is reader_task:
                logger.error(f"WS pubsub reader raised: {exc}")
    finally:
        try:
            if pubsub:
                await pubsub.unsubscribe(channel_name)
                close_fn = getattr(pubsub, "aclose", None) or getattr(pubsub, "close", None)
                if close_fn:
                    await close_fn()
        except Exception:
            pass


async def websocket_inline_optimize(websocket: WebSocket):
    global _LOCAL_WS_CONNS
    from services.websocket_auth import enforce_websocket_limits
    enforce_websocket_limits(websocket, max_size=128 * 1024, max_rate=100, window=60.0)

    # IF-11: Per-IP connection rate limit — reject before accept()
    if not enforce_websocket_connection_rate(websocket):
        await websocket.close(code=1008, reason="connection_rate_limit_exceeded")
        return

    endpoint = "/api/ws/inline-optimize"
    negotiation = negotiate_websocket_auth(websocket)
    trace_id = get_websocket_trace_id(websocket)
    websocket.state.trace_id = trace_id
    websocket.state.auth_source = negotiation.source
    if not negotiation.valid:
        await reject_websocket_auth(websocket, endpoint, negotiation, negotiation.reason or "invalid_protocol")
        return

    await websocket.accept(subprotocol=negotiation.selected_subprotocol)
    record_ws_negotiation(endpoint, negotiation, "accepted")
    try:
        payload = await websocket.receive_json()

        raw_prompt = (payload.get("prompt") or payload.get("raw_prompt") or "").strip()
        if raw_prompt:
            request = PromptAnalysisRequest(
                raw_prompt=raw_prompt,
                audience=payload.get("audience") or "",
                output_format=payload.get("output_format") or "",
                tone=payload.get("tone") or "",
                domain=payload.get("domain") or "",
                chatbot_name=payload.get("chatbot_name") or "AI chatbot",
                constraints=payload.get("constraints") or [],
                context_notes=payload.get("context_notes") or [],
                enable_optimization=bool(payload.get("enable_optimization")),
                model_provider=payload.get("model_provider") or "groq",
                model_name=payload.get("model_name") or "llama-3.1-8b-instant",
                ab_test_enabled=bool(payload.get("ab_test_enabled")),
                compare_models=payload.get("compare_models") or [],
                organization_id=payload.get("organization_id"),
                competitive_context=payload.get("competitive_context") or "",
                channel_focus=payload.get("channel_focus") or "",
                budget_resources=payload.get("budget_resources") or "",
                differentiation=payload.get("differentiation") or "",
                force_ui_requirements=bool(payload.get("force_ui_requirements")),
                target_mode=payload.get("target_mode") or "auto",
                bypass_cache=bool(payload.get("bypass_cache")),
                compression_enabled=bool(payload.get("compression_enabled", True)),
                target_reduction_pct=float(payload.get("target_reduction_pct") or 35.0),
                token_cap=payload.get("token_cap"),
                auto_fix_mode=bool(payload.get("auto_fix_mode")),
                debug_mode=bool(payload.get("debug_mode")),
            )

            # ── Idempotency Check ─────────────────────────────────
            idem_key = payload.get("idempotency_key") or websocket.headers.get("X-Idempotency-Key")
            redis = shared_state.get_cache_redis_client()

            ws_token = negotiation.token
            payload_token = (payload.get("token") or "").strip()
            auth_token = ws_token or payload_token
            if not auth_token:
                raise HTTPException(status_code=401, detail="WebSocket auth token required")
            if not await enforce_websocket_auth_replay_safety(websocket, endpoint, negotiation):
                return

            # ── Decode Token Expiry ──
            from auth import verify_token
            token_payload = await verify_token(auth_token)
            token_exp = token_payload.get("exp") if token_payload else None
            if token_exp and time.time() > token_exp:
                raise HTTPException(status_code=401, detail="Token has expired")

            subject = await _subject_from_token(auth_token)
            websocket.state.user_subject = subject
            
            from services.policy_engine import ExecutionPolicyEngine
            request_payload = request.model_dump()
            
            # Policy Engine encapsulates tenant binding, quota checking, cost admission, and priority
            tenant, local_user_id, priority = await ExecutionPolicyEngine.pre_execution_policy(
                subject=subject,
                payload=request_payload,
                requested_org_id=request.organization_id,
            )
            
            org_id = tenant.org_id
            request.organization_id = org_id
            user_id = local_user_id
            request_payload["organization_id"] = org_id
            request_payload["priority"] = priority

            # ── Per-Tenant Quotas (Redis + local backup) ──
            tenant_id = str(org_id)
            tenant_ws_quota = 10
            redis_quota_key = f"ws_conns:{tenant_id}"
            conn_accepted_quota = False
            r_client = shared_state.get_cache_redis_client()

            if r_client:
                try:
                    current_conns = await r_client.incr(redis_quota_key)
                    await r_client.expire(redis_quota_key, 28800)  # 8 hours TTL
                    if current_conns > tenant_ws_quota:
                        await r_client.decr(redis_quota_key)
                        raise HTTPException(status_code=429, detail="WebSocket connection quota exceeded for tenant")
                    conn_accepted_quota = True
                except HTTPException:
                    raise
                except Exception as quota_exc:
                    logger.warning("ws_inline_optimize: Redis quota check failed: %s", quota_exc)
            
            if not conn_accepted_quota:
                from collections import defaultdict
                if "_LOCAL_WS_CONNS" not in globals():
                    _LOCAL_WS_CONNS = defaultdict(int)
                
                current_conns = _LOCAL_WS_CONNS[tenant_id] + 1
                if current_conns > tenant_ws_quota:
                    raise HTTPException(status_code=429, detail="WebSocket connection quota exceeded for tenant")
                _LOCAL_WS_CONNS[tenant_id] = current_conns

            if idem_key and redis:
                existing_job = await redis.get(f"idem:{org_id}:{idem_key}")
                if existing_job:
                    logger.info("IDEM_HIT: found existing job_id=%s for key=%s", existing_job, idem_key)
                    await _ws_send_json(websocket, {"type": "accepted", "status": "accepted", "job_id": existing_job})
                    await _relay_queued_job_stream(websocket, existing_job, token_exp=token_exp)
                    return

            if _allow_loadtest_ws_bypass(websocket, payload):
                prompt_request = _build_prompt_request_from_analysis_request(request)
                fast_result = _build_fast_loadtest_result(prompt_request)
                await _stream_result_over_websocket(websocket, fast_result)
                return

            queue_name = choose_queue(priority=priority, enable_optimization=bool(request_payload.get("enable_optimization")))

            job_id = f"ws-{int(time.time() * 1000)}-{os.getpid()}"
            # Fix 4: Propagate correlation ID from WebSocket connection into the queue payload.
            correlation_id = websocket.query_params.get("correlation_id") or trace_id
            try:
                shard_key = str(subject or request_payload.get("organization_id") or raw_prompt[:64] or job_id)
                await enqueue_job(
                    queue_name,
                    {
                        "job_id": job_id,
                        "requested_by": subject,
                        "org_id": org_id,
                        "queue": queue_name,
                        "request": request_payload,
                        "created_at": time.time(),
                        "correlation_id": correlation_id,
                    },
                    shard_key=shard_key,

                )
            except QueueOverloadedError as exc:
                raise HTTPException(status_code=429, detail=str(exc)) from exc
            await mark_job_queued(job_id, queue_name, requested_by=subject, org_id=org_id)

            # ── Store Idempotency Key ─────────────────────────────
            if idem_key and redis:
                await redis.set(f"idem:{org_id}:{idem_key}", job_id, ex=600)  # 10 minute expiry

            await _relay_queued_job_stream(websocket, job_id, token_exp=token_exp)
            return

        job_id = (payload.get("job_id") or "").strip()
        if not job_id:
            await _ws_send_json(websocket, {"type": "error", "message": "prompt/raw_prompt or job_id is required"})
            await websocket.close(code=1000)
            return

        await _relay_queued_job_stream(websocket, job_id, token_exp=token_exp)

    except WebSocketDisconnect as exc:
        logger.info("Client disconnected clean %s", exc.code)
        WS_DISCONNECTS_TOTAL.labels(code=exc.code).inc()
    except HTTPException as exc:
        logger.warning("Inline optimize websocket request rejected: %s", exc.detail)
        WS_DISCONNECTS_TOTAL.labels(code=1008).inc()
        try:
            await _ws_send_json(websocket, {"type": "error", "message": str(exc.detail)})
            await websocket.close(code=1008)
        except Exception:
            pass
    except Exception as exc:
        logger.exception("Inline optimize websocket error")
        WS_DISCONNECTS_TOTAL.labels(code=1011).inc()
        try:
            await _ws_send_json(websocket, {"type": "error", "message": str(exc)})
            await websocket.close(code=1011)
        except Exception:
            pass
    finally:
        # Decrement connection quotas
        try:
            if 'org_id' in locals():
                tenant_id = str(org_id)
                if 'conn_accepted_quota' in locals() and conn_accepted_quota and r_client:
                    await r_client.decr(redis_quota_key)
                else:
                    if "_LOCAL_WS_CONNS" in globals() and tenant_id in _LOCAL_WS_CONNS:
                        _LOCAL_WS_CONNS[tenant_id] = max(0, _LOCAL_WS_CONNS[tenant_id] - 1)
        except Exception:
            pass
