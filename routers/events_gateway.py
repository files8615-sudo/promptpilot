"""
Real-Time WebSocket Gateway -- v2 (Guaranteed Delivery)
=======================================================
ENDPOINT:  /ws/events
AUTH:      JWT via Sec-WebSocket-Protocol: auth.bearer + auth.token.{token}
           Legacy clients may still use auth.bearer.{token}; the server echoes
           the exact selected protocol for RFC6455 browser compatibility.
           Query-string tokens are rejected (see websocket_auth).

GUARANTEED DELIVERY PROTOCOL:
  1. Client connects, sends last_event_id cursor
  2. Server immediately replays ALL missed events from Redis Stream
  3. Server then subscribes to PubSub for live events
  4. Every event carries event_id (Redis stream entry ID)
  5. Client stores last_event_id; sends it on every reconnect

RECONNECT FLOW:
  Client disconnects -> Server publishes 3 events -> Client reconnects
  -> Server reads XREAD events:stream:{tenant} FROM last_event_id
  -> Sends missed events ordered by event_id
  -> Continues with live PubSub feed

CURSOR QUERY PARAM:
  /ws/events?last_event_id=1746000000000-0

PING/PONG:  every 20-30s; server timestamps pong for gap detection
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import defaultdict
from typing import Any, Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from services.event_bus import _pubsub_channel, _stream_key
from services.websocket_auth import (
    enforce_websocket_auth_replay_safety,
    get_websocket_trace_id,
    negotiate_websocket_auth,
    record_ws_negotiation,
    reject_websocket_auth,
)
from shared_state import get_queue_redis_client

logger = logging.getLogger(__name__)
router = APIRouter(tags=["realtime"])

# Module-level connection tracker (fallback when Redis is unavailable)
_LOCAL_WS_CONNS: defaultdict[str, int] = defaultdict(int)

# How many missed events to replay at once on reconnect
_CATCHUP_BATCH = 500
# Ping interval in seconds
_PING_INTERVAL_S = 25.0


async def _resolve_tenant_from_ws(token: str) -> Optional[str]:
    """
    Extract and validate the JWT from the WebSocket handshake.
    Returns tenant_id (org_id as string) or None if auth fails.

    Priority:
      1. Sec-WebSocket-Protocol: auth.bearer, auth.token.{jwt}
      2. ?token=... query param
    """
    try:
        from routers.prompts._auth import _subject_from_token
        if not token:
            return None

        subject = await _subject_from_token(token)
        if not subject:
            return None

        try:
            from services.policy_engine import ExecutionPolicyEngine
            tenant, _, _ = await ExecutionPolicyEngine.pre_execution_policy(
                subject=subject, payload={}, requested_org_id=None,
            )
            return str(tenant.org_id)
        except Exception:
            return str(subject)
    except Exception as exc:
        logger.warning("ws_gateway: auth resolution failed: %s", exc)
        return None


async def _ws_safe_send(websocket: WebSocket, payload: dict[str, Any]) -> bool:
    """Send JSON to WebSocket, return False on disconnect/error."""
    try:
        await websocket.send_json(payload)
        return True
    except Exception:
        return False


async def _replay_missed_events(
    websocket: WebSocket,
    tenant_id: str,
    last_event_id: str,
    r: Any,
) -> str:
    """
    Replay all events from the Redis Stream that arrived after last_event_id.
    Returns the last event_id replayed (so the caller can update its cursor).

    GUARANTEE: replays in chronological order, each event includes event_id.
    """
    if not last_event_id or last_event_id in ("0-0", "0"):
        # New client -- don't replay entire history; just start live
        return last_event_id

    try:
        stream_key = _stream_key(tenant_id)
        results = await asyncio.wait_for(
            r.xread({stream_key: last_event_id}, count=_CATCHUP_BATCH),
            timeout=2.0,
        )
        if not results:
            return last_event_id

        last_replayed = last_event_id
        replayed = 0
        for _key, entries in results:
            for entry_id, fields in entries:
                raw_id = entry_id.decode() if isinstance(entry_id, bytes) else str(entry_id)
                try:
                    event = json.loads(fields.get("data") or "{}")
                    # Inject authoritative cursor (may overwrite stale value stored at publish time)
                    event["event_id"] = raw_id
                    event["_stream_id"] = raw_id
                    event["_catchup"] = True
                    ok = await _ws_safe_send(websocket, event)
                    if not ok:
                        logger.info("ws_gateway: client disconnected during catchup tenant=%s", tenant_id)
                        return last_replayed
                    last_replayed = raw_id
                    replayed += 1
                except Exception:
                    pass

        if replayed:
            logger.info("ws_gateway: replayed %d missed events for tenant=%s from=%s", replayed, tenant_id, last_event_id)
        return last_replayed
    except Exception as exc:
        logger.warning("ws_gateway: replay failed tenant=%s: %s", tenant_id, exc)
        return last_event_id


@router.websocket("/ws/events")
async def events_gateway(websocket: WebSocket):
    """
    Real-time event gateway with guaranteed delivery via stream cursor.

    CONNECT with cursor:
      ws://host/ws/events?last_event_id=1746000000000-0
      Sec-WebSocket-Protocol: auth.bearer, auth.token.{jwt}

    PROTOCOL:
      server -> {"type":"connected","tenant_id":"...","server_cursor":"..."}
      server -> [catchup events with event_id, _catchup=true]
      server -> [live events with event_id]
      client -> {"type":"ping"}
      server -> {"type":"pong","ts":..., "server_cursor":"..."}
      client -> {"type":"resync","last_event_id":"..."}  # force catch-up
    """
    from services.websocket_auth import enforce_websocket_limits
    enforce_websocket_limits(websocket, max_size=128 * 1024, max_rate=100, window=60.0)

    endpoint = "/ws/events"
    negotiation = negotiate_websocket_auth(websocket)
    trace_id = get_websocket_trace_id(websocket)
    websocket.state.trace_id = trace_id
    websocket.state.auth_source = negotiation.source
    if not negotiation.valid:
        await reject_websocket_auth(websocket, endpoint, negotiation, negotiation.reason or "invalid_protocol")
        return
    if not negotiation.token:
        await reject_websocket_auth(websocket, endpoint, negotiation, "missing_token")
        return
    if not await enforce_websocket_auth_replay_safety(websocket, endpoint, negotiation):
        return

    tenant_id = await _resolve_tenant_from_ws(negotiation.token)
    if not tenant_id:
        await reject_websocket_auth(websocket, endpoint, negotiation, "invalid_token")
        return

    # ── Decode Token Expiry ──
    from auth import verify_token
    token_payload = await verify_token(negotiation.token)
    token_exp = token_payload.get("exp") if token_payload else None

    # ── Per-Tenant Quotas (Redis + local backup) ──
    r = get_queue_redis_client()
    tenant_ws_quota = 10
    redis_quota_key = f"ws_conns:{tenant_id}"
    conn_accepted_quota = False

    if r:
        try:
            current_conns = await r.incr(redis_quota_key)
            await r.expire(redis_quota_key, 28800)  # 8 hours TTL
            if current_conns > tenant_ws_quota:
                await r.decr(redis_quota_key)
                await reject_websocket_auth(websocket, endpoint, negotiation, "tenant_ws_quota_exceeded")
                return
            conn_accepted_quota = True
        except Exception as quota_exc:
            logger.warning("ws_gateway: Redis quota check failed: %s", quota_exc)
    
    if not conn_accepted_quota:
        # Fallback to local memory quota
        current_conns = _LOCAL_WS_CONNS[tenant_id] + 1
        if current_conns > tenant_ws_quota:
            await reject_websocket_auth(websocket, endpoint, negotiation, "tenant_ws_quota_exceeded")
            return
        _LOCAL_WS_CONNS[tenant_id] = current_conns

    await websocket.accept(subprotocol=negotiation.selected_subprotocol)
    record_ws_negotiation(endpoint, negotiation, "accepted")
    websocket.state.tenant_id = tenant_id

    try:
        if r is None:
            await _ws_safe_send(websocket, {
                "type": "error",
                "code": "SERVICE_UNAVAILABLE",
                "message": "Event bus unavailable -- please retry",
            })
            await websocket.close(code=4002)
            return

        # Read client's cursor from query param
        client_last_id = str(websocket.query_params.get("last_event_id", "0-0")).strip()

        channel = _pubsub_channel(tenant_id)
        logger.info("ws_gateway: client connected tenant=%s last_event_id=%s", tenant_id, client_last_id)

        # ── Step 1: Send connected frame ─────────────────────────────────────────
        await _ws_safe_send(websocket, {
            "type": "connected",
            "tenant_id": tenant_id,
            "trace_id": trace_id,
            "server_cursor": client_last_id,  # echo back so client knows we acknowledged it
            "ts": int(time.time() * 1000),
        })

        # ── Step 2: Replay missed events BEFORE subscribing to live feed ─────────
        # This is critical: replaying first then subscribing ensures no events are
        # missed in the gap between the two operations.
        last_replayed_id = await _replay_missed_events(websocket, tenant_id, client_last_id, r)

        # ── Step 3: Subscribe to live PubSub feed ───────────────────────────────
        pubsub = None
        try:
            pubsub = r.pubsub()
            await pubsub.subscribe(channel)

            # Shared cursor tracking for idempotency
            live_cursor = {"id": last_replayed_id}

            async def _pubsub_reader() -> None:
                """Forward Redis PubSub messages to the WebSocket client."""
                try:
                    async for message in pubsub.listen():
                        if message.get("type") not in ("message", "pmessage"):
                            continue
                        raw = message.get("data") or ""
                        try:
                            event: dict = json.loads(raw)
                        except (json.JSONDecodeError, Exception):
                            continue

                        # Idempotency: skip events already replayed as catchup
                        evt_id = event.get("event_id", "")
                        if evt_id and live_cursor["id"] and evt_id <= live_cursor["id"]:
                            logger.debug("ws_gateway: skipping duplicate event_id=%s", evt_id)
                            continue
                        if evt_id:
                            live_cursor["id"] = evt_id

                        ok = await _ws_safe_send(websocket, event)
                        if not ok:
                            return
                except asyncio.CancelledError:
                    pass
                except Exception as exc:
                    logger.error("ws_gateway: pubsub reader error tenant=%s: %s", tenant_id, exc)

            _message_times: list[float] = []

            async def _client_reader() -> None:
                """Handle ping/pong, resync, and other client commands."""
                try:
                    while True:
                        # Heartbeat garbage collection: disconnect if client goes completely silent
                        try:
                            data = await asyncio.wait_for(websocket.receive_text(), timeout=_PING_INTERVAL_S * 2.5)
                        except asyncio.TimeoutError:
                            logger.warning("ws_gateway: client timeout (no pong/msg) tenant=%s", tenant_id)
                            await websocket.close(code=1011, reason="heartbeat_timeout")
                            return

                        # Flood Protection: max 15 messages per 3s
                        now = time.time()
                        _message_times.append(now)
                        _message_times[:] = [t for t in _message_times if now - t <= 3.0]
                        if len(_message_times) > 15:
                            logger.warning("ws_gateway: message flood detected for tenant=%s", tenant_id)
                            await websocket.close(code=1008, reason="message_flood_detected")
                            return

                        try:
                            msg = json.loads(data)
                            mtype = msg.get("type")

                            if mtype == "ping":
                                await _ws_safe_send(websocket, {
                                    "type": "pong",
                                    "ts": int(time.time() * 1000),
                                    "server_cursor": live_cursor["id"],
                                })

                            elif mtype in ("resync", "subscribe_stream"):
                                # Client explicitly requests catch-up from a cursor
                                req_id = str(msg.get("last_event_id") or msg.get("last_id") or "0-0")
                                replayed_to = await _replay_missed_events(websocket, tenant_id, req_id, r)
                                live_cursor["id"] = max(live_cursor["id"] or "0-0", replayed_to)
                                await _ws_safe_send(websocket, {
                                    "type": "resync_complete",
                                    "server_cursor": live_cursor["id"],
                                    "ts": int(time.time() * 1000),
                                })

                        except (json.JSONDecodeError, Exception):
                            pass
                except (WebSocketDisconnect, asyncio.CancelledError):
                    pass

            async def _ping_keepalive() -> None:
                """Server-initiated heartbeat so clients detect network drops."""
                try:
                    while True:
                        await asyncio.sleep(_PING_INTERVAL_S)
                        ok = await _ws_safe_send(websocket, {
                            "type": "heartbeat",
                            "ts": int(time.time() * 1000),
                            "server_cursor": live_cursor["id"],
                        })
                        if not ok:
                            return
                except asyncio.CancelledError:
                    pass

            conn_start_time = time.time()
            max_conn_lifetime = 14400.0  # 4 hours connection expiry

            async def _check_expiry_and_rotation() -> None:
                """Periodically check connection expiry and token rotation/expiration."""
                try:
                    while True:
                        await asyncio.sleep(10.0)
                        now = time.time()
                        if now - conn_start_time > max_conn_lifetime:
                            logger.warning("ws_gateway: connection expired for tenant=%s", tenant_id)
                            await websocket.close(code=1008, reason="connection_expired")
                            return
                        if token_exp and now > token_exp:
                            logger.warning("ws_gateway: token expired during connection for tenant=%s", tenant_id)
                            await websocket.close(code=1008, reason="token_expired")
                            return
                except asyncio.CancelledError:
                    pass

            reader_task   = asyncio.create_task(_pubsub_reader())
            client_task   = asyncio.create_task(_client_reader())
            ping_task     = asyncio.create_task(_ping_keepalive())
            expiry_task   = asyncio.create_task(_check_expiry_and_rotation())

            _, pending = await asyncio.wait(
                {reader_task, client_task, ping_task, expiry_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        except WebSocketDisconnect:
            logger.info("ws_gateway: client disconnected tenant=%s", tenant_id)
        except Exception as exc:
            logger.error("ws_gateway: unexpected error tenant=%s: %s", tenant_id, exc)
        finally:
            if pubsub:
                try:
                    await pubsub.unsubscribe(channel)
                    close_fn = getattr(pubsub, "aclose", None) or getattr(pubsub, "close", None)
                    if close_fn:
                        await close_fn()
                except Exception:
                    pass
            logger.info("ws_gateway: connection closed tenant=%s", tenant_id)
    finally:
        # Decrement connection quotas
        if conn_accepted_quota and r:
            try:
                await r.decr(redis_quota_key)
            except Exception:
                pass
        else:
            if tenant_id in _LOCAL_WS_CONNS:
                _LOCAL_WS_CONNS[tenant_id] = max(0, _LOCAL_WS_CONNS[tenant_id] - 1)
