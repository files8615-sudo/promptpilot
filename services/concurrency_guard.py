"""
Global Concurrency Guard -- Phase 2.3

Tracks active requests and active LLM calls globally via Redis INCR/DECR.
Prevents thundering-herd collapse under load spikes.

Design:
- Two Redis counters per pod-group: active_requests and active_llm_calls
- Atomic INCR on entry, DECR on exit (via context manager)
- If limits exceeded: reject (503) OR downgrade LLM model (cost-aware)
- TTL-based safety reset: counters auto-expire if a pod crashes mid-request

Redis keys:
    concurrency:active_requests   (global)
    concurrency:active_llm_calls  (global)
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from typing import AsyncGenerator, Optional

from fastapi import HTTPException

logger = logging.getLogger(__name__)

# Configurable limits
MAX_ACTIVE_REQUESTS = int(os.getenv("MAX_ACTIVE_REQUESTS", "2000"))
MAX_ACTIVE_LLM_CALLS = int(os.getenv("MAX_ACTIVE_LLM_CALLS", "200"))
COUNTER_TTL_SECONDS = int(os.getenv("CONCURRENCY_COUNTER_TTL", "120"))

# Redis keys
_KEY_REQUESTS = "concurrency:active_requests"
_KEY_LLM_CALLS = "concurrency:active_llm_calls"

# ── Lua scripts ────────────────────────────────────────────────
_INCR_LUA = """
local key     = KEYS[1]
local max_val = tonumber(ARGV[1])
local ttl     = tonumber(ARGV[2])
local current = redis.call('INCR', key)
redis.call('EXPIRE', key, ttl)
if current > max_val then
    redis.call('DECR', key)
    return {0, current - 1}
end
return {1, current}
"""

_DECR_LUA = """
local key = KEYS[1]
local cur = tonumber(redis.call('GET', key) or '0')
if cur > 0 then
    redis.call('DECR', key)
end
return math.max(0, cur - 1)
"""

# ── In-memory fallback counter ─────────────────────────────────
_local_requests = 0
_local_llm = 0
_local_lock = asyncio.Lock()


async def _safe_incr_via_wrapper(key: str, max_value: int) -> tuple[bool, int]:
    """Atomic INCR + check via redis_client_wrapper with health tracking."""
    from services.redis_client_wrapper import get_redis_wrapper
    wrapper = get_redis_wrapper()

    result = await wrapper.execute_lua(
        _INCR_LUA, 1,
        key, str(max_value), str(COUNTER_TTL_SECONDS),
        fallback_value=None,
        timeout=0.15,
        label="concurrency_incr",
    )
    if result is None:
        return True, 0  # fail open if Lua fails
    return bool(result[0]), int(result[1])


async def _safe_decr_via_wrapper(key: str) -> None:
    """DECR with floor at 0 via wrapper."""
    from services.redis_client_wrapper import get_redis_wrapper
    wrapper = get_redis_wrapper()
    await wrapper.execute_lua(
        _DECR_LUA, 1, key,
        fallback_value=0,
        timeout=0.15,
        label="concurrency_decr",
    )


async def _local_incr(counter_name: str, max_value: int) -> tuple[bool, int]:
    """In-memory fallback counter when Redis is unavailable."""
    global _local_requests, _local_llm
    async with _local_lock:
        if counter_name == "requests":
            if _local_requests >= max_value:
                return False, _local_requests
            _local_requests += 1
            return True, _local_requests
        else:
            if _local_llm >= max_value:
                return False, _local_llm
            _local_llm += 1
            return True, _local_llm


async def _local_decr(counter_name: str) -> None:
    global _local_requests, _local_llm
    async with _local_lock:
        if counter_name == "requests":
            _local_requests = max(0, _local_requests - 1)
        else:
            _local_llm = max(0, _local_llm - 1)


class ConcurrencyGuard:
    """
    Context manager for tracking and enforcing global concurrency limits.

    Usage -- request gate:
        guard = get_concurrency_guard()
        async with guard.request_gate():
            # process request
            pass

    Usage -- LLM call gate (with downgrade):
        async with guard.llm_gate() as downgraded:
            if downgraded:
                # use cheaper model
                pass
    """

    @contextlib.asynccontextmanager
    async def request_gate(
        self,
        reject_on_limit: bool = True,
    ) -> AsyncGenerator[None, None]:
        """Gate for all HTTP requests. Raises 503 if over limit."""
        from services.redis_client_wrapper import get_redis_wrapper, RedisHealth
        wrapper = get_redis_wrapper()
        acquired = False
        used_local = False

        if wrapper.health.state == RedisHealth.UNAVAILABLE:
            # Redis down -> use in-memory counter with 50% reduced limits
            reduced_limit = MAX_ACTIVE_REQUESTS // 2
            allowed, count = await _local_incr("requests", reduced_limit)
            used_local = True
            if not allowed and reject_on_limit:
                raise HTTPException(
                    status_code=503,
                    detail=f"Server at capacity (degraded mode, {count} active). Retry shortly.",
                    headers={"Retry-After": "5"},
                )
            acquired = allowed
        else:
            # Redis available (HEALTHY or DEGRADED)
            effective_limit = MAX_ACTIVE_REQUESTS
            if wrapper.health.state == RedisHealth.DEGRADED:
                effective_limit = int(MAX_ACTIVE_REQUESTS * 0.75)  # 25% reduction
            allowed, count = await _safe_incr_via_wrapper(_KEY_REQUESTS, effective_limit)
            if not allowed:
                if reject_on_limit:
                    raise HTTPException(
                        status_code=503,
                        detail=f"Server at capacity ({count} active requests). Retry shortly.",
                        headers={"Retry-After": "3"},
                    )
            else:
                acquired = True

        try:
            yield
        finally:
            if acquired:
                if used_local:
                    await _local_decr("requests")
                else:
                    await _safe_decr_via_wrapper(_KEY_REQUESTS)

    @contextlib.asynccontextmanager
    async def llm_gate(self) -> AsyncGenerator[bool, None]:
        """
        Gate for LLM calls. Yields downgraded=True if over limit.
        Caller should use a cheaper model when downgraded=True.
        """
        from services.redis_client_wrapper import get_redis_wrapper, RedisHealth
        wrapper = get_redis_wrapper()
        acquired = False
        downgraded = False
        used_local = False

        if wrapper.health.state == RedisHealth.UNAVAILABLE:
            # Redis down -> 50% reduced limit, always downgrade
            reduced_limit = MAX_ACTIVE_LLM_CALLS // 2
            allowed, count = await _local_incr("llm", reduced_limit)
            used_local = True
            if not allowed:
                downgraded = True
                logger.warning(
                    "LLM concurrency limit (degraded mode): %d/%d -- downgrading",
                    count, reduced_limit,
                )
            else:
                acquired = True
        else:
            effective_limit = MAX_ACTIVE_LLM_CALLS
            if wrapper.health.state == RedisHealth.DEGRADED:
                effective_limit = int(MAX_ACTIVE_LLM_CALLS * 0.75)
            allowed, count = await _safe_incr_via_wrapper(_KEY_LLM_CALLS, effective_limit)
            if not allowed:
                downgraded = True
                logger.warning(
                    "LLM concurrency limit reached (%d/%d) -- downgrading model",
                    count, effective_limit,
                )
            else:
                acquired = True

        try:
            yield downgraded
        finally:
            if acquired:
                if used_local:
                    await _local_decr("llm")
                else:
                    await _safe_decr_via_wrapper(_KEY_LLM_CALLS)

    async def get_status(self) -> dict:
        """Return current concurrency counters for observability."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not wrapper.health.is_available:
            return {
                "active_requests": _local_requests,
                "active_llm_calls": _local_llm,
                "max_requests": MAX_ACTIVE_REQUESTS // 2,
                "max_llm_calls": MAX_ACTIVE_LLM_CALLS // 2,
                "source": "in_memory_fallback",
                "redis_health": wrapper.health.stats(),
            }

        results = await wrapper.execute_pipeline(
            lambda p: (p.get(_KEY_REQUESTS), p.get(_KEY_LLM_CALLS)),
            fallback_value=[0, 0],
            label="concurrency_status",
        )
        return {
            "active_requests": int(results[0] or 0),
            "active_llm_calls": int(results[1] or 0),
            "max_requests": MAX_ACTIVE_REQUESTS,
            "max_llm_calls": MAX_ACTIVE_LLM_CALLS,
            "redis_health": wrapper.health.stats(),
        }


_guard: Optional[ConcurrencyGuard] = None


def get_concurrency_guard() -> ConcurrencyGuard:
    global _guard
    if _guard is None:
        _guard = ConcurrencyGuard()
    return _guard
