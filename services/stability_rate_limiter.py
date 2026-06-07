"""
Stability Rate Limiter -- v1.0

A dedicated, cross-cutting rate limiter for *system-level changes*,
separate from the per-request API rate limiter.

Tracked change categories
--------------------------
  ROUTING_SHIFT      -- AdaptiveRouter.adjust_tier() changed the tier
  THRESHOLD_UPDATE   -- AdaptiveThresholdTuner.maybe_tune() fired
  POLICY_OVERRIDE    -- PolicyEngineV26.apply_change() succeeded
  CIRCUIT_STATE      -- CircuitBreaker state OPEN/HALF-OPEN transition
  DEGRADATION_EVENT  -- DegradationManager mode transition
  CUSTOM             -- Any caller-defined category

Limits (all configurable via environment variables)
----------------------------------------------------
  STABILITY_MAX_CHANGES_PER_MINUTE  default: 5
  STABILITY_MAX_CHANGES_PER_HOUR    default: 30
  STABILITY_COOLDOWN_SECONDS        default: 12    (inter-change gap)

Storage
-------
Uses Redis sorted-sets for sliding-window counts.
Falls back to in-process deques when Redis is unavailable (single-pod safety only).

Usage
-----
    from services.stability_rate_limiter import get_stability_limiter, ChangeCategory

    limiter = get_stability_limiter()

    allowed, reason = await limiter.check_and_record(ChangeCategory.ROUTING_SHIFT)
    if not allowed:
        logger.warning("Stability limiter blocked routing shift: %s", reason)
        return  # skip the change

    # proceed with change ...
"""
from __future__ import annotations

import asyncio
import collections
import logging
import os
import time
from enum import Enum
from typing import Optional

logger = logging.getLogger(__name__)

# ── Config ─────────────────────────────────────────────────────
MAX_PER_MINUTE = int(os.getenv("STABILITY_MAX_CHANGES_PER_MINUTE", "5"))
MAX_PER_HOUR = int(os.getenv("STABILITY_MAX_CHANGES_PER_HOUR", "30"))
COOLDOWN_SEC = float(os.getenv("STABILITY_COOLDOWN_SECONDS", "12"))
REDIS_KEY_PREFIX = "stability:changes"


class ChangeCategory(str, Enum):
    ROUTING_SHIFT = "routing_shift"
    THRESHOLD_UPDATE = "threshold_update"
    POLICY_OVERRIDE = "policy_override"
    CIRCUIT_STATE = "circuit_state"
    DEGRADATION_EVENT = "degradation_event"
    CUSTOM = "custom"


class StabilityRateLimiter:
    """
    Sliding-window rate limiter for system-level changes.

    check_and_record() atomically:
      1. Counts recent changes in the 1-min and 1-hr windows
      2. Enforces the inter-change cooldown
      3. Records the change if allowed

    Returns (allowed: bool, reason: str).
    """

    def __init__(self) -> None:
        # In-process fallback: deque per category, holds timestamps
        self._local: dict[str, collections.deque] = {}
        self._last_change_ts: dict[str, float] = {}

    # ── Lua script (atomic sliding-window check + record) ──────
    _LUA_CHECK_AND_RECORD = """
local key_min  = KEYS[1]   -- sorted set: last 60 s
local key_hour = KEYS[2]   -- sorted set: last 3600 s
local key_last = KEYS[3]   -- string: last change timestamp

local now       = tonumber(ARGV[1])
local max_min   = tonumber(ARGV[2])
local max_hour  = tonumber(ARGV[3])
local cooldown  = tonumber(ARGV[4])
local member    = ARGV[5]   -- unique id for this change event

-- Prune expired entries
redis.call('ZREMRANGEBYSCORE', key_min,  0, now - 60)
redis.call('ZREMRANGEBYSCORE', key_hour, 0, now - 3600)

-- Check limits
local count_min  = redis.call('ZCARD', key_min)
local count_hour = redis.call('ZCARD', key_hour)

if count_min >= max_min then
    return {0, 'per_minute_limit', count_min, count_hour}
end
if count_hour >= max_hour then
    return {0, 'per_hour_limit', count_min, count_hour}
end

-- Cooldown check
local last_raw = redis.call('GET', key_last)
if last_raw then
    local last = tonumber(last_raw)
    if (now - last) < cooldown then
        return {0, 'cooldown', count_min, count_hour}
    end
end

-- Record change
redis.call('ZADD', key_min,  now, member)
redis.call('ZADD', key_hour, now, member)
redis.call('EXPIRE', key_min,  120)
redis.call('EXPIRE', key_hour, 7200)
redis.call('SET', key_last, tostring(now), 'EX', 7200)
redis.call('INCR', 'stability:total_changes')

return {1, 'ok', count_min + 1, count_hour + 1}
"""

    async def check_and_record(
        self,
        category: ChangeCategory = ChangeCategory.CUSTOM,
        extra_tag: str = "",
    ) -> tuple[bool, str]:
        """
        Check if a system-level change of `category` is allowed right now.

        Returns (allowed, reason).
          allowed = True   -> change may proceed; it has been recorded.
          allowed = False  -> change is blocked; reason says why.
        """
        cat = category.value
        if extra_tag:
            cat = f"{cat}:{extra_tag}"

        # Try Redis first
        result = await self._check_redis(cat)
        if result is not None:
            return result

        # Fallback to in-process
        return self._check_local(cat)

    async def get_stats(self) -> dict:
        """Return current change counts per category for observability."""
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            wrapper = get_redis_wrapper()
            if not wrapper.health.is_available:
                return {"source": "local", "note": "Redis unavailable"}
            r = wrapper.get_raw_client()
            if not r:
                return {}
            now = time.time()
            pipe = r.pipeline()
            for cat in ChangeCategory:
                key_min = f"{REDIS_KEY_PREFIX}:{cat.value}:1m"
                key_hr = f"{REDIS_KEY_PREFIX}:{cat.value}:1h"
                pipe.zcount(key_min, now - 60, "+inf")
                pipe.zcount(key_hr, now - 3600, "+inf")
            pipe.get("stability:total_changes")
            vals = await asyncio.wait_for(pipe.execute(), timeout=0.5)
            stats: dict = {}
            cats = list(ChangeCategory)
            for i, cat in enumerate(cats):
                stats[cat.value] = {
                    "last_1m": int(vals[i * 2] or 0),
                    "last_1h": int(vals[i * 2 + 1] or 0),
                }
            stats["total_all_time"] = int(vals[-1] or 0)
            stats["limits"] = {
                "max_per_minute": MAX_PER_MINUTE,
                "max_per_hour": MAX_PER_HOUR,
                "cooldown_seconds": COOLDOWN_SEC,
            }
            return stats
        except Exception as exc:
            logger.debug("stability limiter: get_stats error: %s", exc)
            return {}

    # ── Private ────────────────────────────────────────────────

    async def _check_redis(self, cat: str) -> Optional[tuple[bool, str]]:
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            wrapper = get_redis_wrapper()
            if not wrapper.health.is_available:
                return None

            r = wrapper.get_raw_client()
            if not r:
                return None

            now = time.time()
            member = f"{cat}:{now:.6f}"
            key_min = f"{REDIS_KEY_PREFIX}:{cat}:1m"
            key_hr = f"{REDIS_KEY_PREFIX}:{cat}:1h"
            key_last = f"{REDIS_KEY_PREFIX}:{cat}:last"

            result = await asyncio.wait_for(
                r.eval(
                    self._LUA_CHECK_AND_RECORD,
                    3,
                    key_min, key_hr, key_last,
                    str(now),
                    str(MAX_PER_MINUTE),
                    str(MAX_PER_HOUR),
                    str(COOLDOWN_SEC),
                    member,
                ),
                timeout=0.4,
            )

            allowed = bool(int(result[0]))
            reason = result[1].decode() if isinstance(result[1], bytes) else str(result[1])

            if not allowed:
                logger.info(
                    "StabilityLimiter: blocked category=%s reason=%s "
                    "counts(1m=%s 1h=%s) limits(1m=%d 1h=%d cooldown=%.0fs)",
                    cat, reason, result[2], result[3],
                    MAX_PER_MINUTE, MAX_PER_HOUR, COOLDOWN_SEC,
                )
            return (allowed, reason)
        except Exception as exc:
            logger.warning("StabilityLimiter: Redis eval error: %s -- falling back", exc)
            return None

    def _check_local(self, cat: str) -> tuple[bool, str]:
        """In-process fallback (single-pod only, no persistence across restarts)."""
        now = time.time()
        dq = self._local.setdefault(cat, collections.deque())

        # Prune old entries
        while dq and now - dq[0] > 3600:
            dq.popleft()

        # Cooldown
        last = self._last_change_ts.get(cat, 0.0)
        if now - last < COOLDOWN_SEC:
            return (False, "cooldown_local")

        # Per-minute
        count_1m = sum(1 for ts in dq if now - ts <= 60)
        if count_1m >= MAX_PER_MINUTE:
            return (False, "per_minute_limit_local")

        # Per-hour
        if len(dq) >= MAX_PER_HOUR:
            return (False, "per_hour_limit_local")

        dq.append(now)
        self._last_change_ts[cat] = now
        return (True, "ok_local")


# ── Singleton ──────────────────────────────────────────────────
_stability_limiter: Optional[StabilityRateLimiter] = None


def get_stability_limiter() -> StabilityRateLimiter:
    global _stability_limiter
    if _stability_limiter is None:
        _stability_limiter = StabilityRateLimiter()
    return _stability_limiter
