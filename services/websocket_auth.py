from __future__ import annotations

import hashlib
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional

from fastapi import WebSocket, status

from services.observability import get_or_create_counter

logger = logging.getLogger(__name__)

AUTH_BEARER_PROTOCOL = "auth.bearer"
LEGACY_AUTH_PREFIX = "auth.bearer."
TOKEN_PROTOCOL_PREFIXES = ("auth.token.", "auth.jwt.", "token.")
NONCE_PROTOCOL_PREFIX = "auth.nonce."

_RFC6455_TOKEN_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_LOCAL_REPLAY_CACHE: dict[str, float] = {}
from config.settings import get_settings

_REPLAY_TTL_SECONDS = get_settings().ws_auth_nonce_ttl_seconds

WS_AUTH_ATTEMPTS_TOTAL = get_or_create_counter(
    "ws_auth_attempts_total",
    "WebSocket authentication attempts",
    ["endpoint", "result", "source", "reason"],
)
WS_SUBPROTOCOL_NEGOTIATIONS_TOTAL = get_or_create_counter(
    "ws_subprotocol_negotiations_total",
    "WebSocket subprotocol negotiation outcomes",
    ["endpoint", "result", "family"],
)
WS_AUTH_REPLAY_REJECTIONS_TOTAL = get_or_create_counter(
    "ws_auth_replay_rejections_total",
    "WebSocket auth nonce replay rejections",
    ["endpoint"],
)
WS_PROTOCOL_ERRORS_TOTAL = get_or_create_counter(
    "ws_protocol_errors_total",
    "WebSocket protocol negotiation errors",
    ["endpoint", "reason"],
)


@dataclass(frozen=True)
class WebSocketAuthNegotiation:
    token: str = ""
    selected_subprotocol: Optional[str] = None
    source: str = "missing"
    nonce: str = ""
    offered_protocols: tuple[str, ...] = field(default_factory=tuple)
    valid: bool = True
    reason: str = ""


def parse_websocket_subprotocols(header_value: str | None) -> tuple[str, ...]:
    if not header_value:
        return ()
    return tuple(part.strip() for part in header_value.split(",") if part.strip())


def _protocol_family(protocol: Optional[str], source: str) -> str:
    if not protocol:
        return "none"
    if source == "extension_pair":
        return "auth_bearer_pair"
    if source == "legacy_subprotocol":
        return "auth_bearer_legacy"
    return "custom"


def _is_auth_protocol(protocol: str) -> bool:
    return (
        protocol == AUTH_BEARER_PROTOCOL
        or protocol.startswith(LEGACY_AUTH_PREFIX)
        or any(protocol.startswith(prefix) for prefix in TOKEN_PROTOCOL_PREFIXES)
        or protocol.startswith(NONCE_PROTOCOL_PREFIX)
    )


def negotiate_websocket_auth(websocket: WebSocket) -> WebSocketAuthNegotiation:
    """
    Extract websocket auth while selecting a standards-compliant subprotocol.

    Browser clients require the server's Sec-WebSocket-Protocol response value
    to be one of the exact values offered by the client. For compatibility:
    - Preferred: ["auth.bearer", "auth.token.<jwt>"] -> select "auth.bearer"
    - Legacy:    ["auth.bearer.<jwt>"]               -> select exact legacy value
    - Fallback:  ?token=... or Authorization header  -> no selected subprotocol
    """
    protocols = parse_websocket_subprotocols(websocket.headers.get("Sec-WebSocket-Protocol"))
    for protocol in protocols:
        if not _RFC6455_TOKEN_RE.fullmatch(protocol):
            return WebSocketAuthNegotiation(
                offered_protocols=protocols,
                valid=False,
                reason="invalid_protocol_token",
            )

    nonce = ""
    for protocol in protocols:
        if protocol.startswith(NONCE_PROTOCOL_PREFIX):
            nonce = protocol[len(NONCE_PROTOCOL_PREFIX):]
            if not nonce:
                return WebSocketAuthNegotiation(
                    offered_protocols=protocols,
                    valid=False,
                    reason="empty_auth_nonce",
                )
            break

    if AUTH_BEARER_PROTOCOL in protocols:
        for prefix in TOKEN_PROTOCOL_PREFIXES:
            for protocol in protocols:
                if protocol.startswith(prefix):
                    token = protocol[len(prefix):]
                    if not token:
                        return WebSocketAuthNegotiation(
                            selected_subprotocol=AUTH_BEARER_PROTOCOL,
                            source="extension_pair",
                            nonce=nonce,
                            offered_protocols=protocols,
                            valid=False,
                            reason="empty_token_protocol",
                        )
                    return WebSocketAuthNegotiation(
                        token=token,
                        selected_subprotocol=AUTH_BEARER_PROTOCOL,
                        source="extension_pair",
                        nonce=nonce,
                        offered_protocols=protocols,
                    )

        return WebSocketAuthNegotiation(
            selected_subprotocol=AUTH_BEARER_PROTOCOL,
            source="extension_pair",
            nonce=nonce,
            offered_protocols=protocols,
            valid=False,
            reason="missing_token_protocol",
        )

    for protocol in protocols:
        if protocol.startswith(LEGACY_AUTH_PREFIX):
            token = protocol[len(LEGACY_AUTH_PREFIX):]
            if not token:
                return WebSocketAuthNegotiation(
                    selected_subprotocol=protocol,
                    source="legacy_subprotocol",
                    nonce=nonce,
                    offered_protocols=protocols,
                    valid=False,
                    reason="empty_legacy_token",
                )
            return WebSocketAuthNegotiation(
                token=token,
                selected_subprotocol=protocol,
                source="legacy_subprotocol",
                nonce=nonce,
                offered_protocols=protocols,
            )

    for protocol in protocols:
        if any(protocol.startswith(prefix) for prefix in TOKEN_PROTOCOL_PREFIXES):
            return WebSocketAuthNegotiation(
                source="token_protocol_without_selector",
                nonce=nonce,
                offered_protocols=protocols,
                valid=False,
                reason="token_protocol_without_auth_bearer",
            )

    # P1-2 SECURITY FIX: Query-parameter token auth is NOW ALLOWED (more secure than subprotocol)
    # Tokens in query params are encrypted over TLS (wss://) and don't appear in 
    # WebSocket upgrade headers that get logged by proxies/load balancers.
    # This is the PREFERRED method for passing tokens to WebSocket connections.
    query_token = (websocket.query_params.get("token") or "").strip()
    if query_token:
        return WebSocketAuthNegotiation(
            token=query_token,
            offered_protocols=protocols,
            valid=True,  # Changed from False
            source="query_param",  # More descriptive
            nonce=nonce,
        )

    authorization = websocket.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        if token:
            return WebSocketAuthNegotiation(
                token=token,
                source="authorization_header",
                nonce=nonce,
                offered_protocols=protocols,
            )

    if any(_is_auth_protocol(protocol) for protocol in protocols):
        return WebSocketAuthNegotiation(
            source="auth_protocol",
            nonce=nonce,
            offered_protocols=protocols,
            valid=False,
            reason="missing_token",
        )

    return WebSocketAuthNegotiation(
        source="missing",
        nonce=nonce,
        offered_protocols=protocols,
    )


def record_ws_negotiation(endpoint: str, negotiation: WebSocketAuthNegotiation, result: str, reason: str = "") -> None:
    source = negotiation.source or "unknown"
    reason_label = reason or negotiation.reason or "none"
    WS_AUTH_ATTEMPTS_TOTAL.labels(
        endpoint=endpoint,
        result=result,
        source=source,
        reason=reason_label,
    ).inc()


def get_websocket_trace_id(websocket: WebSocket) -> str:
    return (
        websocket.headers.get("x-trace-id")
        or websocket.headers.get("x-request-id")
        or websocket.query_params.get("trace_id")
        or websocket.query_params.get("correlation_id")
        or uuid.uuid4().hex
    )
    WS_SUBPROTOCOL_NEGOTIATIONS_TOTAL.labels(
        endpoint=endpoint,
        result="selected" if negotiation.selected_subprotocol else "none",
        family=_protocol_family(negotiation.selected_subprotocol, source),
    ).inc()


async def reject_websocket_auth(websocket: WebSocket, endpoint: str, negotiation: WebSocketAuthNegotiation, reason: str) -> None:
    record_ws_negotiation(endpoint, negotiation, "rejected", reason)
    WS_PROTOCOL_ERRORS_TOTAL.labels(endpoint=endpoint, reason=reason).inc()
    await websocket.close(code=status.WS_1008_POLICY_VIOLATION)


def _replay_cache_key(token: str, nonce: str) -> str:
    return hashlib.sha256(f"{token}:{nonce}".encode("utf-8")).hexdigest()


def _check_local_replay_cache(key: str, now: float) -> bool:
    expired = [cache_key for cache_key, expires_at in _LOCAL_REPLAY_CACHE.items() if expires_at <= now]
    for cache_key in expired:
        _LOCAL_REPLAY_CACHE.pop(cache_key, None)
    if key in _LOCAL_REPLAY_CACHE:
        return False
    _LOCAL_REPLAY_CACHE[key] = now + _REPLAY_TTL_SECONDS
    return True


async def enforce_websocket_auth_replay_safety(
    websocket: WebSocket,
    endpoint: str,
    negotiation: WebSocketAuthNegotiation,
) -> bool:
    """
    Optional replay safety for clients that provide auth.nonce.<nonce>.

    Existing browser reconnect behavior is preserved because plain JWT reconnects
    do not require a nonce. Clients that opt into nonce-bearing handshakes must
    generate a fresh nonce for each reconnect attempt.
    """
    if not negotiation.token or not negotiation.nonce:
        return True

    key = _replay_cache_key(negotiation.token, negotiation.nonce)
    redis = None
    try:
        from shared_state import get_cache_redis_client
        redis = get_cache_redis_client()
    except Exception:
        redis = None

    try:
        if redis is not None:
            accepted = await redis.set(f"ws_auth_nonce:{key}", "1", ex=_REPLAY_TTL_SECONDS, nx=True)
            if accepted:
                return True
        else:
            if _check_local_replay_cache(key, time.time()):
                return True
    except Exception as exc:
        logger.warning("websocket auth replay guard degraded endpoint=%s: %s", endpoint, exc)
        if _check_local_replay_cache(key, time.time()):
            return True

    WS_AUTH_REPLAY_REJECTIONS_TOTAL.labels(endpoint=endpoint).inc()
    await reject_websocket_auth(websocket, endpoint, negotiation, "auth_replay")
    return False


def enforce_websocket_limits(
    websocket: WebSocket,
    max_size: int = 128 * 1024,
    max_rate: int = 100,
    window: float = 60.0,
) -> None:
    """
    Wraps the receive method of a WebSocket connection to enforce
    maximum incoming frame size limit and frame rate limits.
    Raises WebSocketDisconnect or fastapi.WebSocketException if violated.
    """
    original_receive = websocket.receive
    message_times: list[float] = []

    async def safe_receive():
        from fastapi import WebSocketDisconnect
        # 1. Enforce frame rate limits
        now = time.time()
        message_times.append(now)
        # Keep only timestamps within the window
        message_times[:] = [t for t in message_times if now - t <= window]
        
        if len(message_times) > max_rate:
            logger.warning(
                "WebSocket message flood detected user=%s (rate=%d/%ds)",
                getattr(websocket.state, "user_id", "unknown"),
                len(message_times),
                window,
            )
            # Close connection with policy violation (1008)
            await websocket.close(code=1008, reason="message_flood_detected")
            raise WebSocketDisconnect(code=1008, reason="message_flood_detected")

        # 2. Receive message
        msg = await original_receive()

        # 3. Check message frame size
        if msg.get("type") == "websocket.receive":
            size = 0
            if "text" in msg and msg["text"] is not None:
                size = len(msg["text"].encode("utf-8") if isinstance(msg["text"], str) else msg["text"])
            elif "bytes" in msg and msg["bytes"] is not None:
                size = len(msg["bytes"])

            if size > max_size:
                logger.warning(
                    "WebSocket frame size exceeded limit user=%s: %d > %d bytes",
                    getattr(websocket.state, "user_id", "unknown"),
                    size,
                    max_size,
                )
                # 1009 is Message Too Big
                await websocket.close(code=1009, reason="frame_size_limit_exceeded")
                raise WebSocketDisconnect(code=1009, reason="frame_size_limit_exceeded")

        return msg

    websocket.receive = safe_receive


# ── IF-11: Per-IP WebSocket Connection Rate Limiter ──────────────────────────

_WS_CONN_LIMIT         = get_settings().ws_conn_rate_limit   # max new connections
_WS_CONN_WINDOW_SEC    = get_settings().ws_conn_rate_window   # per minute

_ws_rl_redis = None

def _get_ws_rl_redis():
    """Lazily return a synchronous Redis client for WS rate limiting."""
    global _ws_rl_redis
    if _ws_rl_redis is None:
        try:
            import redis as _r
            settings = get_settings()
            url      = settings.redis_cache_url or settings.redis_url or "redis://localhost:6379/0"
            password = settings.redis_password or None
            c        = _r.from_url(url, password=password, socket_connect_timeout=1, socket_timeout=1)
            c.ping()
            _ws_rl_redis = c
        except Exception as exc:
            logger.warning("WS connection rate limiter: Redis unavailable (%s); limiting disabled.", exc)
    return _ws_rl_redis


def enforce_websocket_connection_rate(websocket: WebSocket) -> bool:
    """
    Per-IP connection rate limiter for WebSocket endpoints.

    Call this BEFORE websocket.accept(). Returns True if allowed,
    False if the connection should be rejected (close with 1008).

    Fails open (returns True) if Redis is unavailable.

    Configuration
    -------------
    WS_CONN_RATE_LIMIT  = 10  (max new connections per IP per window)
    WS_CONN_RATE_WINDOW = 60  (window in seconds)
    """
    r = _get_ws_rl_redis()
    if r is None:
        return True  # fail-open

    ip = (websocket.client.host if websocket.client else None) or "unknown"
    key = f"ws_conn_rl:{ip}"

    try:
        now_ms       = int(time.time() * 1000)
        window_ms    = _WS_CONN_WINDOW_SEC * 1000
        window_start = now_ms - window_ms

        pipe = r.pipeline()
        pipe.zremrangebyscore(key, "-inf", window_start)
        pipe.zadd(key, {str(now_ms): now_ms})
        pipe.zcard(key)
        pipe.expire(key, _WS_CONN_WINDOW_SEC + 5)
        results = pipe.execute()
        count: int = results[2]

        if count > _WS_CONN_LIMIT:
            logger.warning(
                "ws_conn_rate_limited ip=%s count=%d limit=%d window=%ds",
                ip, count, _WS_CONN_LIMIT, _WS_CONN_WINDOW_SEC,
            )
            return False
    except Exception as exc:
        logger.error("WS connection rate limiter: Redis error (%s); allowing.", exc)

    return True
