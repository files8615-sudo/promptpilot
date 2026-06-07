"""
WebSocket Manager -- Phase 5 (PubSub Backpressure Upgrade)

Replaces the unbounded list-based connection manager with:
1. Per-client async queue with fixed buffer (MAX_BUFFER = 50 messages)
2. Drop-oldest policy when client is slow (FIFO tail-drop)
3. Send timeout per client (prevents one slow client blocking broadcast)
4. Connection health tracking (missed messages counter)
5. Redis PubSub subscriber for cross-pod fan-out

Memory safety: 5000 clients × 50 messages × 1KB = 250MB max.
For typical 200-byte analytics messages: 5000 × 50 × 200B = 50MB.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Optional

from fastapi import WebSocket, WebSocketDisconnect
from observability.instruments import record_ws_event, record_ws_latency
from observability.sdk import get_tracer

logger = logging.getLogger(__name__)

MAX_BUFFER_PER_CLIENT = int(os.getenv("WS_CLIENT_BUFFER", "50"))
SEND_TIMEOUT_SECS = float(os.getenv("WS_SEND_TIMEOUT", "2.0"))
MAX_CONNECTIONS = int(os.getenv("WS_MAX_CONNECTIONS", "5000"))
# WS re-auth: re-validate bearer token every N seconds.
# Must be < ACCESS_TOKEN_TTL_SECONDS (default 900) so a revoked token is
# evicted within one interval.  Default: 300 s (5 minutes).
WS_REAUTH_INTERVAL_SECS = int(os.getenv("WS_REAUTH_INTERVAL_SECONDS", "300"))


@dataclass
class ManagedConnection:
    websocket: WebSocket
    client_id: str
    connected_at: float = field(default_factory=time.time)
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=MAX_BUFFER_PER_CLIENT))
    messages_sent: int = 0
    messages_dropped: int = 0
    send_task: Optional[asyncio.Task] = None
    # WS re-auth fields
    bearer_token: Optional[str] = None          # raw JWT passed at handshake
    reauth_task: Optional[asyncio.Task] = None  # periodic re-validation loop


class BoundedWebSocketManager:
    """
    WebSocket manager with per-client bounded queues.

    Usage (in FastAPI endpoint):
        manager = get_ws_manager()
        await manager.handle_connection(websocket, client_id=user_id)

    Usage (fan-out from any coroutine):
        await manager.broadcast({"type": "update", "data": ...})
    """

    def __init__(self):
        # connections per-tenant: { tenant_label: { client_id: ManagedConnection } }
        self._connections: dict[str, dict[str, ManagedConnection]] = {}
        self._lock = asyncio.Lock()
        self._pubsub_task: Optional[asyncio.Task] = None

    # ── Connection lifecycle ────────────────────────────────────

    async def connect(self, websocket: WebSocket, client_id: str, tenant_id: str | None = None) -> Optional[ManagedConnection]:
        """Register a new connection. Returns None if at capacity."""
        tenant_label = tenant_id or "global"
        async with self._lock:
            tenant_map = self._connections.setdefault(tenant_label, {})
            total = sum(len(m) for m in self._connections.values())
            if total >= MAX_CONNECTIONS:
                logger.warning(
                    "WS capacity reached (%d/%d) -- rejecting client %s",
                    total, MAX_CONNECTIONS, client_id,
                )
                await websocket.close(code=1013, reason="Server at capacity")
                return None

            conn = ManagedConnection(websocket=websocket, client_id=client_id)
            # Start per-client sender task
            conn.send_task = asyncio.create_task(
                self._sender_loop(conn),
                name=f"ws_sender_{tenant_label}_{client_id}",
            )
            tenant_map[client_id] = conn

            try:
                from services.observability import ACTIVE_WS_CONNECTIONS
                ACTIVE_WS_CONNECTIONS.inc()
            except Exception:
                pass
            try:
                record_ws_event("connect")
            except Exception:
                pass
            logger.debug("WS connected: %s (total=%d)", client_id, len(self._connections))
            return conn

    async def disconnect(self, client_id: str, tenant_id: str | None = None) -> None:
        """Cleanly disconnect and remove a client."""
        tenant_label = tenant_id or "global"
        async with self._lock:
            tenant_map = self._connections.get(tenant_label, {})
            conn = tenant_map.pop(client_id, None)

        if conn:
            # Cancel sender loop
            if conn.send_task and not conn.send_task.done():
                conn.send_task.cancel()
                try:
                    await conn.send_task
                except asyncio.CancelledError:
                    pass
            # Cancel re-auth loop
            if conn.reauth_task and not conn.reauth_task.done():
                conn.reauth_task.cancel()
                try:
                    await conn.reauth_task
                except asyncio.CancelledError:
                    pass

            try:
                from services.observability import ACTIVE_WS_CONNECTIONS
                ACTIVE_WS_CONNECTIONS.dec()
            except Exception:
                pass

            try:
                record_ws_event("disconnect")
            except Exception:
                pass

            logger.debug(
                "WS disconnected: %s tenant=%s sent=%d dropped=%d",
                client_id, tenant_label, conn.messages_sent, conn.messages_dropped,
            )

    async def handle_connection(
        self,
        websocket: WebSocket,
        client_id: str,
        tenant_id: str | None = None,
        on_message=None,
        subprotocol: str | None = None,
        bearer_token: str | None = None,
    ) -> None:
        """
        Full lifecycle handler for a WebSocket connection.
        Accepts, registers, pumps messages, and cleans up on disconnect.

        WS RE-AUTH: Pass `bearer_token` to enable periodic token re-validation.
        The re-auth loop runs every WS_REAUTH_INTERVAL_SECS seconds.
        On failure (expired / revoked) the connection is closed with 1008.
        """
        await websocket.accept(subprotocol=subprotocol)
        conn = await self.connect(websocket, client_id, tenant_id=tenant_id)
        if conn is None:
            return

        # WS RE-AUTH: start the periodic re-validation loop if a token was provided
        if bearer_token:
            conn.bearer_token = bearer_token
            conn.reauth_task = asyncio.create_task(
                self._token_reauth_loop(conn),
                name=f"ws_reauth_{tenant_id or 'global'}_{client_id}",
            )

        try:
            while True:
                # Receive with timeout -- allows detecting dead connections
                try:
                    data = await asyncio.wait_for(websocket.receive_text(), timeout=30.0)
                    if on_message:
                        await on_message(tenant_id, client_id, data)
                except asyncio.TimeoutError:
                    # Send a ping to detect dead connection
                    await websocket.send_text(json.dumps({"type": "ping"}))
        except (WebSocketDisconnect, Exception):
            pass
        finally:
            await self.disconnect(client_id)

    # ── Fan-out ─────────────────────────────────────────────────

    async def broadcast(self, message: dict | str, tenant_id: str | None = None) -> None:
        """
        Fan-out to all connected clients via their individual queues.
        Never blocks -- uses put_nowait with tail-drop on overflow.
        """
        if isinstance(message, dict):
            payload = json.dumps(message, separators=(",", ":"))
        else:
            payload = message

        async with self._lock:
            if tenant_id is None:
                clients = [c for m in self._connections.values() for c in m.values()]
            else:
                clients = list(self._connections.get(tenant_id, {}).values())

        for conn in clients:
            try:
                conn.queue.put_nowait(payload)
            except asyncio.QueueFull:
                # Drop oldest (dequeue front, enqueue new at back)
                try:
                    conn.queue.get_nowait()
                    conn.queue.put_nowait(payload)
                    conn.messages_dropped += 1
                    logger.debug(
                        "WS tail-drop for slow client %s (dropped=%d)",
                        conn.client_id, conn.messages_dropped,
                    )
                except Exception:
                    pass
            finally:
                try:
                    # record broadcast metric per message
                    record_ws_event("message_tx")
                except Exception:
                    pass

    async def send_to(self, client_id: str, message: dict | str, tenant_id: str | None = None) -> bool:
        """Send a message to a specific client. Returns False if not connected."""
        async with self._lock:
            tenant_map = self._connections.get(tenant_id or "global", {})
            conn = tenant_map.get(client_id)
        if not conn:
            return False

        payload = json.dumps(message, separators=(",", ":")) if isinstance(message, dict) else message
        try:
            conn.queue.put_nowait(payload)
            return True
        except asyncio.QueueFull:
            conn.messages_dropped += 1
            return False

    # ── Per-client sender loop ──────────────────────────────────

    async def _sender_loop(self, conn: ManagedConnection) -> None:
        """
        Dedicated sender task per client. Drains the client's queue and
        sends to the WebSocket with a per-send timeout.
        """
        while True:
            try:
                message = await asyncio.wait_for(conn.queue.get(), timeout=30.0)
                try:
                    tracer = get_tracer()
                    start = time.perf_counter()
                    with tracer.start_as_current_span("ws.send") as span:
                        span.set_attribute("client.id", conn.client_id)
                        span.set_attribute("message.size", len(message) if isinstance(message, str) else 0)
                        await asyncio.wait_for(conn.websocket.send_text(message), timeout=SEND_TIMEOUT_SECS)
                    latency = (time.perf_counter() - start) * 1000.0
                    try:
                        record_ws_latency(latency, message_type="push")
                    except Exception:
                        pass
                    conn.messages_sent += 1
                    conn.queue.task_done()
                except asyncio.TimeoutError:
                    logger.warning("WS send timeout for client %s", conn.client_id)
                    conn.messages_dropped += 1
                except Exception as exc:
                    logger.debug("WS send error for %s: %s", conn.client_id, exc)
                    break  # Connection is dead -- exit sender loop
            except asyncio.TimeoutError:
                continue  # Queue was empty for 30s -- keep waiting
            except asyncio.CancelledError:
                break

    # ── Token re-auth loop ──────────────────────────────────────

    async def _token_reauth_loop(self, conn: ManagedConnection) -> None:
        """
        WS RE-AUTH FIX: Periodically re-validate the bearer token to ensure
        revoked or expired tokens cannot keep a WebSocket session alive beyond
        WS_REAUTH_INTERVAL_SECS.

        On validation failure:
          1. Sends a JSON close reason to the client.
          2. Closes the WebSocket with code 1008 (Policy Violation).
          3. Cancels itself — the receiver loop in handle_connection will then
             receive a WebSocketDisconnect and call disconnect() for cleanup.
        """
        from services.secure_token_store import get_secure_token_store
        store = get_secure_token_store()

        while True:
            try:
                await asyncio.sleep(WS_REAUTH_INTERVAL_SECS)
            except asyncio.CancelledError:
                return

            token = conn.bearer_token
            if not token:
                # No token stored — cannot re-auth; close defensively
                logger.warning(
                    "ws_reauth: no bearer token on connection %s — closing",
                    conn.client_id,
                )
                try:
                    await conn.websocket.close(code=1008, reason="Session token unavailable")
                except Exception:
                    pass
                return

            try:
                claims = await store.validate_access_token(token)
            except Exception as exc:
                logger.warning("ws_reauth: validation error client=%s: %s", conn.client_id, exc)
                claims = None

            if not claims:
                logger.warning(
                    "ws_reauth: token expired or revoked for client=%s — closing WS 1008",
                    conn.client_id,
                )
                try:
                    await conn.websocket.send_text(
                        json.dumps({"type": "auth_expired", "reason": "Token expired or revoked"})
                    )
                except Exception:
                    pass
                try:
                    await conn.websocket.close(code=1008, reason="Token expired or revoked")
                except Exception:
                    pass
                return

            logger.debug(
                "ws_reauth: token OK client=%s sub=%s",
                conn.client_id, claims.get("sub", "?"),
            )

    # ── Stats ───────────────────────────────────────────────────

    def stats(self) -> dict:
        total_dropped = sum(c.messages_dropped for m in self._connections.values() for c in m.values())
        total_active = sum(len(m) for m in self._connections.values())
        return {
            "active_connections": total_active,
            "max_connections": MAX_CONNECTIONS,
            "total_messages_dropped": total_dropped,
            "tenants": list(self._connections.keys()),
        }


# ── Backward-compatible module-level instance ─────────────────
# Keeps compatibility with code that imports `manager` directly.

_manager_instance: Optional[BoundedWebSocketManager] = None


def get_ws_manager() -> BoundedWebSocketManager:
    global _manager_instance
    if _manager_instance is None:
        _manager_instance = BoundedWebSocketManager()
    return _manager_instance


# Legacy alias for backward compatibility
class RedisConnectionManager(BoundedWebSocketManager):
    """Backward-compatible alias. Prefer BoundedWebSocketManager directly."""
    pass


redis_url = os.getenv("REDIS_URL", None)
manager = get_ws_manager()
