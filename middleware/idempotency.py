"""
middleware/idempotency.py  -- v2.0
----------------------------------
Production-grade idempotency middleware for FastAPI.
Prevents duplicate processing of requests with the same Idempotency-Key header.

Flow:
  1. Extract/derive an idempotency key (from header or body hash).
  2. Check Redis for an existing response under that key.
  3. If found -> return cached response immediately (HTTP 200 with X-Idempotent-Replayed: true).
  4. If not found -> acquire distributed lock (SETNX), process request, store result with 24h TTL.

Handles:
  - Concurrent identical requests (one processes, others wait up to 5s then replay).
  - Partial write failures (cleanup on exception).
  - Missing Redis (fallback: process normally, log warning).
  - IDEMPOTENCY_REQUIRED=true  -> 422 if Idempotency-Key header is absent on POST.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from typing import Any, Callable, Optional

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

logger = logging.getLogger(__name__)

# Paths that must NEVER be cached (auth mutations, WebSocket upgrades, health checks)
_EXEMPT_PATHS = frozenset({
    "/auth/login",
    "/auth/register",
    "/auth/refresh",
    "/auth/logout",
    "/auth/token",
    "/auth/mfa/verify",
    "/auth/mfa/enroll",
    "/auth/mfa/confirm",
    # OAuth PKCE flow â€” public auth endpoints, not subject to idempotency enforcement
    "/auth/oauth/authorize",
    "/auth/oauth/callback",
    "/auth/oauth/token",
    "/health",
    "/metrics",
    "/ws",
    "/api/billing/webhook/stripe",
    "/api/billing/webhook/razorpay",
    "/api/payments/webhook/stripe",
    "/api/payments/webhook/razorpay",
    "/user/erasure-verify",
    "/api/user/erasure-verify",
    "/api/security/csp-report",
})

# When True, POST requests without an Idempotency-Key header are rejected (422).
# Set IDEMPOTENCY_REQUIRED=false in .env to make the header optional.
_IDEMPOTENCY_REQUIRED: bool = os.getenv("IDEMPOTENCY_REQUIRED", "true").lower() == "true"

_IDEMPOTENCY_TTL_SECONDS = 86_400        # 24 hours
_LOCK_TTL_SECONDS = 30                   # Max hold time for in-flight processing lock
_LOCK_POLL_INTERVAL_SECONDS = 0.15       # How often to retry acquiring a lock
_LOCK_WAIT_TIMEOUT_SECONDS = 25.0        # Max total time to wait for another process


def _is_exempt(path: str) -> bool:
    if any(path.startswith(p) for p in _EXEMPT_PATHS):
        return True
    # WebSocket upgrades
    if "/ws" in path:
        return True
    return False


def _get_redis():
    """Return the cache Redis client; returns None if unavailable."""
    try:
        from shared_state import get_cache_redis_client
        return get_cache_redis_client()
    except Exception:
        return None


async def _redis_set(redis, key: str, value: str, ex: int) -> bool:
    try:
        await asyncio.wait_for(redis.set(key, value, ex=ex), timeout=1.0)
        return True
    except Exception as exc:
        logger.warning("idempotency: redis SET failed: %s", exc)
        return False


async def _redis_get(redis, key: str) -> Optional[str]:
    try:
        result = await asyncio.wait_for(redis.get(key), timeout=1.0)
        return result if isinstance(result, str) else (result.decode() if result else None)
    except Exception as exc:
        logger.debug("idempotency: redis GET failed: %s", exc)
        return None


async def _redis_setnx(redis, key: str, value: str, ex: int) -> bool:
    """Set key only if it does not exist. Returns True if set successfully."""
    try:
        result = await asyncio.wait_for(redis.set(key, value, ex=ex, nx=True), timeout=1.0)
        return bool(result)
    except Exception as exc:
        logger.debug("idempotency: redis SETNX failed: %s", exc)
        return False


async def _redis_delete(redis, key: str) -> None:
    try:
        await asyncio.wait_for(redis.delete(key), timeout=1.0)
    except Exception as exc:
        logger.warning("idempotency: redis DELETE failed: %s", exc)


def _derive_key(tenant_id: str, path: str, body: bytes, header_key: Optional[str]) -> str:
    """
    Build a deterministic idempotency key.
    Priority: explicit Idempotency-Key header -> hash(tenant_id + path + body).
    """
    if header_key:
        # Namespace by tenant to avoid cross-tenant collisions
        raw = f"{tenant_id}:{header_key}"
    else:
        raw = f"{tenant_id}:{path}:{hashlib.sha256(body).hexdigest()}"
    digest = hashlib.sha256(raw.encode()).hexdigest()
    return f"idempotency:{digest}"


class IdempotencyMiddleware(BaseHTTPMiddleware):
    """
    Starlette/FastAPI middleware that enforces request idempotency via Redis.
    Safe for all write endpoints (POST, PUT, PATCH).
    GET/DELETE/OPTIONS requests are transparently passed through.
    """

    def __init__(self, app: ASGIApp):
        super().__init__(app)

    async def dispatch(self, request: Request, call_next: Callable) -> Response:

        # Only enforce for mutating methods
        if request.method not in {"POST", "PUT", "PATCH"}:
            return await call_next(request)

        path = request.url.path
        if _is_exempt(path):
            return await call_next(request)

        # â”€â”€ Enforce Idempotency-Key presence â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        if request.method == "POST" and _IDEMPOTENCY_REQUIRED:
            if not request.headers.get("Idempotency-Key"):
                return JSONResponse(
                    status_code=422,
                    content={
                        "detail": "Idempotency-Key header is required for POST requests.",
                        "code": "MISSING_IDEMPOTENCY_KEY",
                    },
                )

        # Read body (Starlette streams body once; we cache it for downstream consumption)
        try:
            body: bytes = await request.body()
        except Exception:
            body = b""

        # Namespace by (tenant_id, user_id) to prevent cross-user key collisions.
        # When tenant_id is not set (guest requests), we still scope by user_id so
        # two different authenticated users with the same client-supplied key don't
        # replay each other's cached responses.
        tenant_id: str = str(getattr(request.state, "tenant_id", None) or "global")
        user_id: str = str(getattr(request.state, "user_id", None) or "anon")
        header_key: Optional[str] = request.headers.get("Idempotency-Key")
        idempotency_key = _derive_key(f"{tenant_id}:{user_id}", path, body, header_key)
        lock_key = f"{idempotency_key}:lock"

        redis = _get_redis()
        # â”€â”€ Bypass when Redis is unavailable or system is degraded â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        # Rather than fail-closed (503) or spam warnings, we process the request
        # normally.  The DegradationManager will restore Redis-backed enforcement
        # automatically once Redis recovers.
        if redis is None:
            logger.debug("idempotency: Redis unavailable, bypassing for path=%s", path)
            response = await call_next(request)
            response.headers["X-Idempotency-Degraded"] = "true"
            return response

        try:
            from services.degradation_manager import get_degradation_manager
            if get_degradation_manager().is_degraded:
                logger.debug("idempotency: system degraded, bypassing for path=%s", path)
                response = await call_next(request)
                response.headers["X-Idempotency-Degraded"] = "true"
                return response
        except Exception:
            pass

        # â”€â”€ Check for existing cached response â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        cached = await _redis_get(redis, idempotency_key)
        if cached:
            try:
                payload = json.loads(cached)
                response = JSONResponse(
                    content=payload.get("body"),
                    status_code=payload.get("status_code", 200),
                    headers={
                        "X-Idempotent-Replayed": "true",
                        "X-Idempotency-Key": idempotency_key,
                    },
                )
                logger.info(
                    "idempotency: replaying cached response. key=%s path=%s",
                    idempotency_key[:16], path,
                )
                return response
            except Exception as parse_exc:
                logger.warning("idempotency: failed to parse cached payload: %s", parse_exc)

        # â”€â”€ Acquire distributed lock â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        acquired = await _redis_setnx(redis, lock_key, "1", ex=_LOCK_TTL_SECONDS)

        if not acquired:
            # Another instance is already processing this request -- wait and replay
            logger.info(
                "idempotency: waiting for concurrent request. key=%s path=%s",
                idempotency_key[:16], path,
            )
            deadline = time.monotonic() + _LOCK_WAIT_TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                await asyncio.sleep(_LOCK_POLL_INTERVAL_SECONDS)
                cached = await _redis_get(redis, idempotency_key)
                if cached:
                    try:
                        payload = json.loads(cached)
                        return JSONResponse(
                            content=payload.get("body"),
                            status_code=payload.get("status_code", 200),
                            headers={
                                "X-Idempotent-Replayed": "true",
                                "X-Idempotency-Key": idempotency_key,
                            },
                        )
                    except Exception:
                        break

            # Lock holder may have crashed -- fall through and process
            logger.warning(
                "idempotency: timed out waiting for concurrent lock. Processing anyway. key=%s",
                idempotency_key[:16],
            )

        # â”€â”€ Attach body back to the request for downstream handlers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        # Override the receive callable so the body can be read again by route handlers
        async def _receive():
            return {"type": "http.request", "body": body, "more_body": False}

        request._receive = _receive  # type: ignore[attr-defined]

        # â”€â”€ Process the actual request â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        response: Response
        try:
            response = await call_next(request)
        except Exception as exc:
            await _redis_delete(redis, lock_key)
            raise

        # â”€â”€ Persist response in Redis â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        # Only cache successful 2xx responses to avoid caching transient errors
        if 200 <= response.status_code < 300:
            try:
                # Consume body from streaming response
                body_chunks: list[bytes] = []
                async for chunk in response.body_iterator:  # type: ignore[attr-defined]
                    body_chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
                response_body = b"".join(body_chunks)

                try:
                    response_json = json.loads(response_body)
                except Exception:
                    response_json = response_body.decode(errors="replace")

                payload_to_cache = json.dumps({
                    "status_code": response.status_code,
                    "body": response_json,
                })
                await _redis_set(redis, idempotency_key, payload_to_cache, ex=_IDEMPOTENCY_TTL_SECONDS)

                # Reconstruct response with original headers
                cached_response = Response(
                    content=response_body,
                    status_code=response.status_code,
                    headers=dict(response.headers),
                    media_type=response.media_type,
                )
                cached_response.headers["X-Idempotency-Key"] = idempotency_key
                await _redis_delete(redis, lock_key)
                return cached_response

            except Exception as cache_exc:
                logger.error("idempotency: failed to cache response: %s", cache_exc)

        await _redis_delete(redis, lock_key)
        return response


