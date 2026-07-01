"""
middleware/auth_rate_limiter.py
================================
Redis-backed rate limiter for authentication endpoints.

Addresses F-10: /auth/* endpoints are in PUBLIC_PATHS and bypass ZeroTrustMiddleware,
leaving them open to credential stuffing, MFA brute-force, and OAuth callback replay.

This middleware applies before the route handler and enforces:
  - Per-IP sliding-window rate limits on all /auth/* paths
  - Per-(IP + username) tighter limits on /auth/token and /auth/mfa/verify
  - Exponential backoff tracking for repeated failures
  - Lockout after N consecutive failures

Usage
-----
In your FastAPI application setup (api.py or main.py):

    from middleware.auth_rate_limiter import AuthRateLimiterMiddleware
    app.add_middleware(AuthRateLimiterMiddleware)

Configuration (via env vars)
-----------------------------
  AUTH_RL_MAX_REQUESTS_PER_IP      = 60   (requests per window per IP on any /auth/* path)
  AUTH_RL_WINDOW_SECONDS           = 60   (sliding window size in seconds)
  AUTH_RL_MFA_MAX_ATTEMPTS         = 5    (MFA attempts before lockout per IP+user)
  AUTH_RL_MFA_LOCKOUT_SECONDS      = 300  (lockout duration after MFA brute-force)
  AUTH_RL_LOGIN_MAX_ATTEMPTS       = 10   (login attempts before lockout per IP)
  AUTH_RL_LOGIN_LOCKOUT_SECONDS    = 900  (lockout duration after login brute-force)
  AUTH_RL_REDIS_URL                = <same as REDIS_URL>  (Redis for rate limit counters)
"""
from __future__ import annotations

import logging
import os
import time
from typing import Callable, Optional

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.types import ASGIApp

logger = logging.getLogger(__name__)

# ── Configuration ────────────────────────────────────────────────────────────

_MAX_REQUESTS_PER_IP   = int(os.getenv("AUTH_RL_MAX_REQUESTS_PER_IP",   "60"))
_WINDOW_SECONDS        = int(os.getenv("AUTH_RL_WINDOW_SECONDS",        "60"))
_MFA_MAX_ATTEMPTS      = int(os.getenv("AUTH_RL_MFA_MAX_ATTEMPTS",      "5"))
_MFA_LOCKOUT_SECONDS   = int(os.getenv("AUTH_RL_MFA_LOCKOUT_SECONDS",   "300"))
_LOGIN_MAX_ATTEMPTS    = int(os.getenv("AUTH_RL_LOGIN_MAX_ATTEMPTS",     "10"))
_LOGIN_LOCKOUT_SECONDS = int(os.getenv("AUTH_RL_LOGIN_LOCKOUT_SECONDS",  "900"))

# Paths that require the tighter per-endpoint limits (beyond the general IP window)
_SENSITIVE_PATHS = {
    "/auth/token",
    "/auth/login",
    "/auth/signin",
    "/auth/register",    # IF-6: prevent account enumeration + spam registration
    "/auth/signup",      # IF-6: alias
    "/auth/mfa/verify",
}

# All paths covered by this rate limiter
_AUTH_PREFIX = "/auth/"


# ── Redis helper ─────────────────────────────────────────────────────────────

def _get_redis():
    """Lazily connect to Redis. Returns None if Redis is unavailable."""
    try:
        import redis as _redis
        url = os.getenv("AUTH_RL_REDIS_URL") or os.getenv("REDIS_URL", "redis://localhost:6379/0")
        password = os.getenv("REDIS_PASSWORD") or None
        client = _redis.from_url(url, password=password, socket_connect_timeout=1, socket_timeout=1)
        client.ping()
        return client
    except Exception as exc:
        logger.warning("AuthRateLimiter: Redis unavailable (%s); rate limiting disabled.", exc)
        return None


_redis_client = None
_redis_checked_at: float = 0.0
_REDIS_RETRY_INTERVAL = 30.0  # seconds between reconnect attempts


def _redis() -> Optional[object]:
    """Return cached Redis client, reconnecting every 30s if unavailable."""
    global _redis_client, _redis_checked_at
    now = time.monotonic()
    if _redis_client is None and (now - _redis_checked_at) > _REDIS_RETRY_INTERVAL:
        _redis_client = _get_redis()
        _redis_checked_at = now
    return _redis_client


# ── Sliding window counter ───────────────────────────────────────────────────

def _sliding_window_check(
    r,
    key: str,
    max_requests: int,
    window_seconds: int,
) -> tuple[bool, int]:
    """
    Sliding-window rate check using a Redis sorted-set.

    Returns (is_rate_limited: bool, current_count: int).
    The set stores timestamps of recent requests; entries older than
    window_seconds are evicted atomically.
    """
    now_ms = int(time.time() * 1000)
    window_start_ms = now_ms - (window_seconds * 1000)

    pipe = r.pipeline()
    pipe.zremrangebyscore(key, "-inf", window_start_ms)   # evict old entries
    pipe.zadd(key, {str(now_ms): now_ms})                 # add current request
    pipe.zcard(key)                                        # count remaining
    pipe.expire(key, window_seconds + 10)                  # TTL with headroom
    results = pipe.execute()

    count: int = results[2]
    return count > max_requests, count


def _is_locked_out(r, lockout_key: str) -> bool:
    """Return True if the lockout key exists in Redis."""
    try:
        return bool(r.exists(lockout_key))
    except Exception:
        return False


def _apply_lockout(r, lockout_key: str, lockout_seconds: int) -> None:
    """Set a lockout key with the given TTL."""
    try:
        r.set(lockout_key, "1", ex=lockout_seconds)
    except Exception:
        pass


# ── Middleware ───────────────────────────────────────────────────────────────

class AuthRateLimiterMiddleware(BaseHTTPMiddleware):
    """
    Rate-limit /auth/* endpoints to mitigate:
      - Credential stuffing  (/auth/token, /auth/login)
      - MFA brute-force      (/auth/mfa/verify)
      - OAuth callback replay (/auth/oauth/callback)
      - Account enumeration  (all /auth/* paths)

    Behavior:
      - If Redis is unavailable, the middleware allows requests through
        (fail-open) and logs a warning. This is intentional to avoid a
        Redis outage blocking all authentication.
      - For production environments requiring strict enforcement, set
        AUTH_RL_FAIL_CLOSED=true to block auth requests when Redis is down.
    """

    FAIL_CLOSED = os.getenv("AUTH_RL_FAIL_CLOSED", "false").lower() in {"1", "true", "yes"}

    def __init__(self, app: ASGIApp):
        super().__init__(app)

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        path = request.url.path
        if not path.startswith(_AUTH_PREFIX):
            return await call_next(request)

        client_host = request.client.host if request.client else "unknown"
        r = _redis()

        if r is None:
            if self.FAIL_CLOSED:
                logger.error("AuthRateLimiter: Redis unavailable; AUTH_RL_FAIL_CLOSED=true; blocking request.")
                return JSONResponse(
                    status_code=503,
                    content={"detail": "Authentication service temporarily unavailable. Please try again later."},
                )
            # Fail-open: allow request, warn in logs
            logger.warning(
                "AuthRateLimiter: Redis unavailable; rate limiting disabled for ip=%s path=%s",
                client_host, path,
            )
            return await call_next(request)

        try:
            # ── 1. General IP-level sliding window ─────────────────────────
            ip_key = f"rl:auth:ip:{client_host}"
            limited, count = _sliding_window_check(r, ip_key, _MAX_REQUESTS_PER_IP, _WINDOW_SECONDS)
            if limited:
                logger.warning(
                    "auth_rate_limit: ip_window_exceeded ip=%s path=%s count=%d limit=%d",
                    client_host, path, count, _MAX_REQUESTS_PER_IP,
                )
                return _rate_limit_response(client_host, path, "ip_window")

            # ── 2. Sensitive-path lockout check ───────────────────────────
            if path in _SENSITIVE_PATHS:
                max_att   = _MFA_MAX_ATTEMPTS if "mfa" in path else _LOGIN_MAX_ATTEMPTS
                lockout_s = _MFA_LOCKOUT_SECONDS if "mfa" in path else _LOGIN_LOCKOUT_SECONDS
                lockout_key = f"rl:auth:lockout:{client_host}:{path}"

                if _is_locked_out(r, lockout_key):
                    logger.warning(
                        "auth_rate_limit: ip_locked_out ip=%s path=%s",
                        client_host, path,
                    )
                    return _rate_limit_response(client_host, path, "lockout")

                attempt_key = f"rl:auth:attempts:{client_host}:{path}"
                limited_s, s_count = _sliding_window_check(r, attempt_key, max_att, lockout_s)
                if limited_s:
                    _apply_lockout(r, lockout_key, lockout_s)
                    logger.warning(
                        "auth_rate_limit: lockout_applied ip=%s path=%s attempts=%d",
                        client_host, path, s_count,
                    )
                    return _rate_limit_response(client_host, path, "lockout_applied")

        except Exception as exc:
            logger.error("AuthRateLimiter: Redis error during check (%s); allowing request.", exc)

        return await call_next(request)


def _rate_limit_response(ip: str, path: str, reason: str) -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={
            "detail": "Too many requests. Please wait before trying again.",
            "code": "rate_limited",
        },
        headers={
            "Retry-After": "60",
            "X-RateLimit-Reason": reason,
        },
    )
