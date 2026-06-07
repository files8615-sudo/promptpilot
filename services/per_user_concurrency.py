"""
Per-User Concurrency Isolation -- System 5

Problem:
    Heavy users (many concurrent LLM calls) starve others.
    The global concurrency guard prevents total overload but
    doesn't isolate individual users.

Solution:
    Redis counter per user: concurrency:user:{user_id}
    INCR on entry, DECR on exit (async context manager).
    Reject or queue if > MAX_LLM_PER_USER.

Redis schema:
    Key:   concurrency:user:{user_id}
    Value: INT (current active LLM calls for this user)
    TTL:   60s safety (auto-expire if pod crashes mid-request)

Limits:
    FREE:    MAX_LLM_PER_USER = 2
    STARTER: MAX_LLM_PER_USER = 2
    PRO:     MAX_LLM_PER_USER = 5
    TEAM:    MAX_LLM_PER_USER = 10

Fair Usage:
    When a user exceeds their limit, instead of hard-rejecting (429),
    we offer a brief queue (up to 3s) to absorb short bursts.
    If still over limit after waiting, reject with 429.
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

# ── Per-plan concurrency limits ────────────────────────────────
PER_USER_LIMITS = {
    "free":     int(os.getenv("MAX_LLM_PER_USER_FREE", "2")),
    "starter":  int(os.getenv("MAX_LLM_PER_USER_STARTER", "2")),
    "pro":      int(os.getenv("MAX_LLM_PER_USER_PRO", "5")),
    "team":     int(os.getenv("MAX_LLM_PER_USER_TEAM", "10")),
    "pro_plus": int(os.getenv("MAX_LLM_PER_USER_TEAM", "10")),
    "business": int(os.getenv("MAX_LLM_PER_USER_BUSINESS", "10")),
    "internal": int(os.getenv("MAX_LLM_PER_USER_INTERNAL", "50")),
    "default":  int(os.getenv("MAX_LLM_PER_USER_DEFAULT", "3")),
}

COUNTER_TTL = int(os.getenv("USER_CONCURRENCY_TTL", "60"))
QUEUE_WAIT_SECONDS = float(os.getenv("USER_CONCURRENCY_QUEUE_WAIT", "3.0"))
QUEUE_POLL_INTERVAL = 0.25  # check every 250ms

# ── Lua: atomic INCR + limit check ────────────────────────────
_INCR_USER_LUA = """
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

# ── Lua: DECR with floor at 0 ─────────────────────────────────
_DECR_USER_LUA = """
local key = KEYS[1]
local cur = tonumber(redis.call('GET', key) or '0')
if cur > 0 then
    redis.call('DECR', key)
end
return math.max(0, cur - 1)
"""


class PerUserConcurrency:
    """
    Per-user concurrency isolation for LLM calls.

    Usage:
        pu = get_per_user_concurrency()
        async with pu.guard(user_id="user:42", plan="pro"):
            # This block is concurrency-gated per user
            result = await call_llm(...)
    """

    @contextlib.asynccontextmanager
    async def guard(
        self,
        user_id: str,
        plan: str = "default",
        queue_on_limit: bool = True,
    ) -> AsyncGenerator[dict, None]:
        """
        Async context manager for per-user concurrency gating.

        Yields a dict with:
          - "queued": bool (True if request was queued before proceeding)
          - "active": int (current active count for this user)
          - "limit":  int (max allowed for this plan)

        Raises HTTPException(429) if user is over limit and queueing fails.
        """
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        max_concurrent = PER_USER_LIMITS.get(plan, PER_USER_LIMITS["default"])
        key = f"concurrency:user:{user_id}"
        acquired = False
        queued = False

        if not wrapper.health.is_available:
            # Redis unavailable -> allow with local-only safety (best-effort)
            yield {"queued": False, "active": 0, "limit": max_concurrent, "source": "fallback"}
            return

        # Try to acquire immediately
        allowed, current = await self._try_acquire(wrapper, key, max_concurrent)

        if allowed:
            acquired = True
        elif queue_on_limit:
            # Queue: wait up to QUEUE_WAIT_SECONDS for a slot to open
            queued = True
            deadline = time.monotonic() + QUEUE_WAIT_SECONDS
            while time.monotonic() < deadline:
                await asyncio.sleep(QUEUE_POLL_INTERVAL)
                allowed, current = await self._try_acquire(wrapper, key, max_concurrent)
                if allowed:
                    acquired = True
                    break

            if not acquired:
                logger.warning(
                    "Per-user concurrency limit: user=%s active=%d limit=%d (queued %.1fs, rejected)",
                    user_id, current, max_concurrent, QUEUE_WAIT_SECONDS,
                )
                raise HTTPException(
                    status_code=429,
                    detail=f"Too many concurrent requests. Your plan allows {max_concurrent} simultaneous LLM calls.",
                    headers={
                        "Retry-After": "5",
                        "X-User-Concurrency-Limit": str(max_concurrent),
                        "X-User-Concurrency-Active": str(current),
                    },
                )
        else:
            # No queueing -> immediate reject
            raise HTTPException(
                status_code=429,
                detail=f"Too many concurrent requests ({current}/{max_concurrent}).",
                headers={"Retry-After": "3"},
            )

        try:
            yield {
                "queued": queued,
                "active": current,
                "limit": max_concurrent,
                "source": "redis",
            }
        finally:
            if acquired:
                await self._release(wrapper, key)

    async def get_user_status(self, user_id: str) -> dict:
        """Return current concurrency count for a user."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not wrapper.health.is_available:
            return {"error": "redis_unavailable"}

        key = f"concurrency:user:{user_id}"
        current = await wrapper.execute(
            lambda r: r.get(key),
            fallback_value="0",
            label="user_concurrency_status",
        )
        return {
            "user_id": user_id,
            "active_calls": int(current or 0),
        }

    async def get_heavy_users(self, threshold: int = 3) -> list[dict]:
        """
        Find users with > threshold active calls.
        Only works if Redis SCAN is available. For observability dashboards.
        """
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not wrapper.health.is_available:
            return []

        r = wrapper.get_raw_client()
        if not r:
            return []

        heavy = []
        try:
            cursor = "0"
            while cursor:
                cursor_int = int(cursor)
                cursor_raw, keys = await asyncio.wait_for(
                    r.scan(cursor=cursor_int, match="concurrency:user:*", count=100),
                    timeout=1.0,
                )
                cursor = str(cursor_raw)
                if cursor == "0":
                    cursor = None

                if keys:
                    pipe = r.pipeline()
                    for k in keys:
                        pipe.get(k)
                    values = await asyncio.wait_for(pipe.execute(), timeout=0.5)

                    for k, v in zip(keys, values):
                        count = int(v or 0)
                        if count >= threshold:
                            key_str = k.decode() if isinstance(k, bytes) else k
                            user_id = key_str.replace("concurrency:user:", "")
                            heavy.append({"user_id": user_id, "active_calls": count})
        except Exception as exc:
            logger.debug("Heavy user scan error: %s", exc)

        return sorted(heavy, key=lambda x: x["active_calls"], reverse=True)

    # ── Private ────────────────────────────────────────────────

    async def _try_acquire(self, wrapper, key: str, max_val: int) -> tuple[bool, int]:
        """Atomic INCR + check via Lua. Returns (allowed, current_count)."""
        result = await wrapper.execute_lua(
            _INCR_USER_LUA,
            1,
            key, str(max_val), str(COUNTER_TTL),
            fallback_value=[1, 0],
            timeout=0.15,
            label="user_concurrency_incr",
        )
        if result is None:
            return True, 0  # fail open
        return bool(result[0]), int(result[1])

    async def _release(self, wrapper, key: str) -> None:
        """DECR with floor at 0."""
        await wrapper.execute_lua(
            _DECR_USER_LUA,
            1,
            key,
            fallback_value=0,
            timeout=0.15,
            label="user_concurrency_decr",
        )


# ── Singleton ──────────────────────────────────────────────────
_per_user: Optional[PerUserConcurrency] = None


def get_per_user_concurrency() -> PerUserConcurrency:
    global _per_user
    if _per_user is None:
        _per_user = PerUserConcurrency()
    return _per_user
