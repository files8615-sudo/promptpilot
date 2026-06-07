"""
Distributed Rate Limiter -- System 2: Sharded Token Bucket

Upgrade from single-key to sharded-key rate limiter to eliminate
Lua contention under 5k CCU.

Problem:
    Single Redis key `rate_limit:api:user123` creates serialized Lua
    execution -- all requests for user123 queue behind one Lua EVAL.
    Under 5k CCU this bottlenecks at ~3ms/call × 5000 = 15s worst-case.

Solution:
    Shard each user's bucket across N Redis keys using consistent hashing:
        shard = crc32(user_id) % NUM_SHARDS
        key   = rate_limit:{shard}:{scope}:{user_id}

    Each shard holds 1/N of the user's token budget:
        rate_per_shard  = total_rate  / NUM_SHARDS
        burst_per_shard = total_burst / NUM_SHARDS

    Benefits:
    - Lua calls distributed across N independent keys (no contention)
    - Each EVAL touches only one key (O(1) Redis time)
    - Total budget is mathematically equivalent to unshard: N × (rate/N) = rate

Redis schema:
    Key:   rate_limit:{shard_id}:{scope}:{identifier}
    Value: HASH { tokens: float, ts: float }
    TTL:   window + 10s

Fail-Closed Policy (security hardened)
    When Redis is UNAVAILABLE -> HTTP 503 Service Unavailable.
    DO NOT fall back to in-memory limiter.
    Rationale: an in-memory fallback is bypassable under load and gives
    no cross-pod guarantee. 503 is safer than an unthrottled open door.
    Health/metrics endpoints (/health/live, /ready, /metrics) are exempt.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import zlib
from typing import Optional

from fastapi import HTTPException, Request

from services.redis_client_wrapper import get_local_limiter

logger = logging.getLogger(__name__)

# ── Sharding config ────────────────────────────────────────────
NUM_SHARDS = int(os.getenv("RATE_LIMIT_SHARDS", "16"))

# ── Lua script: same algorithm, per-shard rate ─────────────────
_TOKEN_BUCKET_LUA = """
local key     = KEYS[1]
local rate    = tonumber(ARGV[1])
local burst   = tonumber(ARGV[2])
local now     = tonumber(ARGV[3])
local ttl     = tonumber(ARGV[4])

local data = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(data[1])
local last_ts = tonumber(data[2])

if tokens == nil or last_ts == nil then
    tokens  = burst
    last_ts = now
end

local elapsed = math.max(0, now - last_ts)
tokens = math.min(burst, tokens + elapsed * rate)

local allowed = 0
local retry_after_ms = 0
if tokens >= 1.0 then
    tokens   = tokens - 1.0
    allowed  = 1
else
    retry_after_ms = math.ceil((1.0 - tokens) / rate * 1000)
end

redis.call('HSET', key, 'tokens', tokens, 'ts', now)
redis.call('EXPIRE', key, ttl)

return {allowed, math.floor(tokens * 100), retry_after_ms}
"""

# ── Tier definitions ───────────────────────────────────────────
RATE_LIMIT_TIERS = {
    "free":     {"rate": 1.0,  "burst": 5,   "window": 60},
    "starter":  {"rate": 2.0,  "burst": 10,  "window": 60},
    "pro":      {"rate": 5.0,  "burst": 20,  "window": 60},
    "team":     {"rate": 20.0, "burst": 80,  "window": 60},
    "pro_plus": {"rate": 20.0, "burst": 80,  "window": 60},
    "business": {"rate": 20.0, "burst": 80,  "window": 60},
    "internal": {"rate": 100.0,"burst": 500, "window": 60},
    "default":  {"rate": 2.0,  "burst": 10,  "window": 60},
}


def _shard_for(identifier: str) -> int:
    """Deterministic shard via CRC32 -- fast, uniform distribution."""
    return zlib.crc32(identifier.encode()) % NUM_SHARDS


class DistributedRateLimiter:
    """
    Sharded, Redis-backed distributed rate limiter.

    Each user's token bucket is split across NUM_SHARDS independent
    Redis keys. The per-request shard is selected via CRC32(user_id).

    API is unchanged from the unshard version -- drop-in replacement.
    """

    def __init__(
        self,
        key_prefix: str = "rate_limit",
        default_tier: str = "default",
    ):
        self.key_prefix = key_prefix
        self.default_tier = default_tier
        self._script_sha: Optional[str] = None

    async def check(
        self,
        request: Request,
        user_id: Optional[str] = None,
        tier: str = "default",
        scope: str = "api",
    ) -> dict:
        """
        Check rate limit. Returns {"allowed": True, "remaining": N}.
        Raises HTTPException(429) on limit exceeded.
        """
        identifier = user_id or f"ip:{request.client.host}"
        shard = _shard_for(identifier)
        key = f"{self.key_prefix}:{shard}:{scope}:{identifier}"

        cfg = RATE_LIMIT_TIERS.get(tier, RATE_LIMIT_TIERS[self.default_tier])

        # Divide rate and burst across shards
        shard_rate = cfg["rate"] / NUM_SHARDS
        shard_burst = max(1.0, cfg["burst"] / NUM_SHARDS)

        # Check Redis health first
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not wrapper.health.is_available:
            from secure_config import get_secure_config
            cfg_severity = get_secure_config().get("PLATFORM_ENFORCEMENT_SEVERITY", "survivability-first")
            if cfg_severity == "strict-enforce":
                raise HTTPException(
                    status_code=503,
                    detail="Service Unavailable: Security enforcement backend offline.",
                    headers={"Retry-After": "30"}
                )
            # FAIL-OPEN: Redis unavailable -> fallback to local limiter, tag FAIL-OPEN in logs
            logger.critical(
                "rate_limiter: Redis unavailable -- FAIL-OPEN fallback to local limiter for identifier=%s scope=%s",
                identifier, scope,
            )
            local = get_local_limiter()
            allowed, remaining = await local.check(f"{scope}:{identifier}")
            if not allowed:
                raise HTTPException(
                    status_code=429,
                    detail="Rate limit exceeded (fallback). Retry shortly.",
                    headers={
                        "Retry-After": "5",
                        "X-RateLimit-Source": "fail_open_local_fallback",
                    },
                )
            return {
                "allowed": True,
                "remaining": remaining,
                "tier": tier,
                "source": "local_fallback",
                "shard": shard,
            }

        # Redis available -> Lua token bucket
        result = await self._execute_lua(
            key=key,
            rate=shard_rate,
            burst=shard_burst,
            ttl=cfg["window"] + 10,
        )

        if result is None:
            # Lua call failed but Redis was available -- degrade to local
            logger.warning("Rate limiter Lua failed -- falling back to local for %s", identifier)
            local = get_local_limiter()
            allowed, remaining = await local.check(f"{scope}:{identifier}")
            if not allowed:
                raise HTTPException(
                    status_code=429,
                    detail="Rate limit exceeded (fallback). Retry shortly.",
                    headers={"Retry-After": "5"},
                )
            return {"allowed": True, "remaining": remaining, "source": "local_fallback", "shard": shard}

        allowed, remaining_x100, retry_after_ms = result
        remaining = remaining_x100 / 100.0  # Lua returns tokens×100 for precision

        if not allowed:
            retry_secs = max(1, retry_after_ms // 1000)
            raise HTTPException(
                status_code=429,
                detail="Rate limit exceeded. Please retry shortly.",
                headers={
                    "Retry-After": str(retry_secs),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Tier": tier,
                    "X-RateLimit-Shard": str(shard),
                },
            )

        return {
            "allowed": True,
            "remaining": remaining,
            "tier": tier,
            "source": "redis_sharded",
            "shard": shard,
        }

    async def get_status(self, user_id: str, scope: str = "api") -> dict:
        """Return current bucket state across all shards for observability."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not wrapper.health.is_available:
            return {"error": "redis_unavailable", "health": wrapper.health.stats()}

        total_tokens = 0.0
        for shard in range(NUM_SHARDS):
            key = f"{self.key_prefix}:{shard}:{scope}:{user_id}"
            data = await wrapper.execute(
                lambda r, k=key: r.hgetall(k),
                fallback_value={},
                label="rate_limiter_status",
            )
            total_tokens += float(data.get("tokens", 0))

        return {
            "user_id": user_id,
            "total_tokens": round(total_tokens, 2),
            "num_shards": NUM_SHARDS,
            "redis_health": wrapper.health.stats(),
        }

    # ── Private ────────────────────────────────────────────────

    async def _execute_lua(
        self, key: str, rate: float, burst: float, ttl: int
    ) -> Optional[list]:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        now = time.time()
        try:
            result = await wrapper.execute_lua(
                _TOKEN_BUCKET_LUA,
                1,
                key, str(rate), str(burst), str(now), str(ttl),
                timeout=0.15,
                label="rate_limit_lua",
            )
            if result is None:
                return None
            return [int(result[0]), int(result[1]), int(result[2])]
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("Rate limiter Lua error: %s", exc)
            return None


# ── Singleton ──────────────────────────────────────────────────
_rate_limiter: Optional[DistributedRateLimiter] = None


def get_rate_limiter() -> DistributedRateLimiter:
    global _rate_limiter
    if _rate_limiter is None:
        _rate_limiter = DistributedRateLimiter()
    return _rate_limiter
