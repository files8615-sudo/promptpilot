"""
Premium Concurrency Limiter — Gating active simultaneous premium request streams.
Enforces stream quotas per plan tier: Pro (1), Team (3), Enterprise (10).
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import threading
import time
from typing import AsyncGenerator, Optional
from fastapi import HTTPException
from services.redis_client_wrapper import get_redis_wrapper
from services.plan_config import normalize_plan

logger = logging.getLogger(__name__)

PREMIUM_STREAM_LIMITS = {
    "free": 0,
    "pro": 1,
    "team": 3,
    "enterprise": 10,
}

class PremiumConcurrencyLimiter:
    """
    Enforces active concurrent premium slots per plan.
    Prevents parallel premium streaming requests from draining credits instantly.
    """
    def __init__(self, redis_client=None) -> None:
        self._redis = redis_client
        self._lock = threading.Lock()
        self._local_counters: dict[str, int] = {}

    def _get_client(self):
        if self._redis:
            return self._redis
        wrapper = get_redis_wrapper()
        if wrapper and wrapper.health.is_available:
            return wrapper.get_raw_client()
        return None

    @contextlib.asynccontextmanager
    async def guard(self, user_id: str, plan_code: str) -> AsyncGenerator[dict, None]:
        plan = normalize_plan(plan_code)
        limit = PREMIUM_STREAM_LIMITS.get(plan, 0)
        
        # Free users/BYOK get blocked from premium managed routing
        if limit <= 0:
            raise HTTPException(
                status_code=429,
                detail="Your plan does not allow premium managed concurrent streams. Please BYOK or upgrade.",
            )

        key = f"concurrency:premium:user:{user_id}"
        r = self._get_client()
        acquired = False
        current_active = 0

        if not r:
            # Fallback to local in-memory lock
            with self._lock:
                current_active = self._local_counters.get(user_id, 0)
                if current_active < limit:
                    self._local_counters[user_id] = current_active + 1
                    acquired = True
                    current_active += 1
            
            if not acquired:
                raise HTTPException(
                    status_code=429,
                    detail=f"Too many concurrent premium streams. Your plan allows {limit} active premium stream.",
                )
        else:
            try:
                # Atomic acquisition via Lua script
                lua = """
                local key = KEYS[1]
                local limit = tonumber(ARGV[1])
                local current = tonumber(redis.call('GET', key) or '0')
                if current < limit then
                    redis.call('INCR', key)
                    redis.call('EXPIRE', key, 60) -- 60s safety TTL
                    return {1, current + 1}
                end
                return {0, current}
                """
                res = await r.eval(lua, 1, key, limit)
                acquired = bool(res[0])
                current_active = int(res[1])
            except Exception as e:
                logger.debug("Failed premium concurrency check via Redis: %s. Falling back to open.", e)
                acquired = True  # fallback open

            if not acquired:
                raise HTTPException(
                    status_code=429,
                    detail=f"Too many concurrent premium streams. Your plan allows {limit} active premium streams.",
                )

        try:
            yield {"active": current_active, "limit": limit}
        finally:
            if acquired:
                if not r:
                    with self._lock:
                        if user_id in self._local_counters:
                            self._local_counters[user_id] = max(0, self._local_counters[user_id] - 1)
                else:
                    try:
                        lua_decr = """
                        local key = KEYS[1]
                        local current = tonumber(redis.call('GET', key) or '0')
                        if current > 0 then
                            redis.call('DECR', key)
                        end
                        return math.max(0, current - 1)
                        """
                        await r.eval(lua_decr, 1, key)
                    except Exception:
                        pass

_limiter_instance: Optional[PremiumConcurrencyLimiter] = None

def get_premium_concurrency_limiter() -> PremiumConcurrencyLimiter:
    global _limiter_instance
    if _limiter_instance is None:
        _limiter_instance = PremiumConcurrencyLimiter()
    return _limiter_instance
