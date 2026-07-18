"""
Redis-backed circuit breaker -- shared across all API replicas.

States
------
CLOSED   -> normal operation; requests pass through
OPEN     -> fast-fail; transitions to HALF_OPEN after recovery_timeout seconds
HALF_OPEN -> one probe request allowed; CLOSED on success, OPEN on failure

All state is stored in Redis so every Gunicorn/Uvicorn worker sees the same
view. LLM-critical checks fail closed when Redis is unavailable.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Optional

logger = logging.getLogger(__name__)

# ── Lua scripts for atomic state transitions ──────────────────

# Increment failure counter; flip to OPEN if threshold is reached.
_RECORD_FAILURE_LUA = """
local failures_key = KEYS[1]
local state_key    = KEYS[2]
local successes_key = KEYS[3]
local threshold    = tonumber(ARGV[1])
local window       = tonumber(ARGV[2])
local open_ttl     = tonumber(ARGV[3])

local state = redis.call('GET', state_key)
if state == 'HALF_OPEN' then
    redis.call('DEL', successes_key)
    redis.call('SET', state_key, 'OPEN', 'EX', open_ttl)
    return threshold
else
    local failures = redis.call('INCR', failures_key)
    redis.call('EXPIRE', failures_key, window)
    if failures >= threshold then
        redis.call('SET', state_key, 'OPEN', 'EX', open_ttl)
    end
    return failures
end
"""

# Transition from HALF_OPEN to CLOSED only after N consecutive successes.
_RECORD_SUCCESS_LUA = """
local failures_key = KEYS[1]
local state_key    = KEYS[2]
local successes_key = KEYS[3]
local threshold     = tonumber(ARGV[1])

local state = redis.call('GET', state_key)
if state == 'HALF_OPEN' then
    local successes = redis.call('INCR', successes_key)
    redis.call('EXPIRE', successes_key, 60)
    if successes >= threshold then
        redis.call('DEL', successes_key)
        redis.call('DEL', failures_key)
        redis.call('SET', state_key, 'CLOSED', 'EX', 300)
        return 1
    else
        return 0
    end
else
    redis.call('DEL', failures_key)
    redis.call('DEL', successes_key)
    redis.call('SET', state_key, 'CLOSED', 'EX', 300)
    return 1
end
"""


class InMemoryCircuitBreaker:
    def __init__(self, failure_threshold: int, recovery_timeout: int, consecutive_success_threshold: int):
        self.state = "CLOSED"
        self.failures = 0
        self.opened_at = 0.0
        self.probe_in_flight = False
        self.successes = 0
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.consecutive_success_threshold = consecutive_success_threshold

    def can_request(self) -> bool:
        if self.state == "CLOSED": return True
        if self.state == "OPEN":
            if time.time() - self.opened_at >= self.recovery_timeout:
                self.state = "HALF_OPEN"
                return True
            return False
        if self.state == "HALF_OPEN":
            if self.probe_in_flight: return False
            self.probe_in_flight = True
            return True
        return False

    def record_success(self):
        if self.state == "HALF_OPEN":
            self.successes += 1
            if self.successes >= self.consecutive_success_threshold:
                self.state = "CLOSED"
                self.failures = 0
                self.opened_at = 0.0
                self.probe_in_flight = False
                self.successes = 0
        else:
            self.state = "CLOSED"
            self.failures = 0
            self.opened_at = 0.0
            self.probe_in_flight = False
            self.successes = 0

    def record_failure(self):
        if self.state == "HALF_OPEN":
            self.state = "OPEN"
            self.opened_at = time.time()
            self.probe_in_flight = False
            self.successes = 0
        else:
            self.failures += 1
            if self.failures >= self.failure_threshold:
                self.state = "OPEN"
                self.opened_at = time.time()
                self.probe_in_flight = False
                self.successes = 0

class CircuitBreaker:
    """
    Per-provider circuit breaker backed by Redis.

    Parameters
    ----------
    provider          Logical name used as part of the Redis key prefix.
    failure_threshold Number of failures inside `window` seconds to trip OPEN.
    recovery_timeout  Seconds to wait in OPEN before allowing one probe.
    window            Rolling window in seconds for counting failures.
    """

    def __init__(
        self,
        provider: str,
        model: str = "default",
        failure_threshold: int = 5,
        recovery_timeout: int = 60,
        window: int = 60,
        consecutive_success_threshold: int = 5,
    ) -> None:
        self.provider = provider
        self.model = model or "default"
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.window = window
        self.consecutive_success_threshold = consecutive_success_threshold
        self._failures_key = f"cb:{provider}:{self.model}:fail_count"
        self._state_key = f"cb:{provider}:{self.model}:state"
        self._probe_key = f"cb:{provider}:{self.model}:probe"
        self._opened_at_key = f"cb:{provider}:{self.model}:opened_at"
        self._successes_key = f"cb:{provider}:{self.model}:success_count"
        
        # Local memory fallback state using InMemoryCircuitBreaker
        self._fallback_breaker = InMemoryCircuitBreaker(
            failure_threshold=self.failure_threshold,
            recovery_timeout=self.recovery_timeout,
            consecutive_success_threshold=self.consecutive_success_threshold
        )

    # ── Internal helpers ──────────────────────────────────────

    @staticmethod
    def _get_redis():
        try:
            from shared_state import redis_client  # lazy import avoids circular deps
            return redis_client
        except Exception:
            return None

    def _redis_unavailable_for_critical_check(self) -> bool:
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            return (
                get_redis_wrapper().should_fail_closed("circuit_breaker")
                or self._get_redis() is None
            )
        except Exception:
            return self._get_redis() is None

    async def _get_state(self) -> str:
        # LLM-critical: fail CLOSED (OPEN circuit) when Redis is unavailable.
        # This prevents unknown-state traffic from reaching LLM providers.
        # However, for local development, fallback to the local memory state.
        if self._redis_unavailable_for_critical_check():
            import sys
            from config.settings import get_settings
            settings = get_settings()
            if "pytest" in sys.modules or settings.env.lower() in ("production", "prod", "staging"):
                return "OPEN"
            return self._fallback_breaker.state

        try:
            from services.redis_client_wrapper import get_redis_wrapper, RedisHealth
            wrapper = get_redis_wrapper()
            if wrapper.health.state == RedisHealth.UNAVAILABLE:
                import sys
                from config.settings import get_settings
                settings = get_settings()
                if "pytest" in sys.modules or settings.env.lower() in ("production", "prod", "staging"):
                    return "OPEN"
                logger.debug(
                    "CircuitBreaker[%s/%s] Redis UNAVAILABLE -> fallback in memory",
                    self.provider, self.model,
                )
                return self._fallback_breaker.state
        except Exception:
            pass

        r = self._get_redis()
        if not r:
            return self._fallback_breaker.state
        try:
            state = await asyncio.wait_for(r.get(self._state_key), timeout=0.15)
            return (state or "CLOSED").upper()
        except Exception:
            return self._fallback_breaker.state  # timeout / error → fallback


    # ── Public interface ──────────────────────────────────────

    async def can_request(self) -> bool:
        """Return True if the caller should proceed with the request."""
        state = await self._get_state()
        
        if state == "CLOSED":
            return True
            
        import random
        if state == "OPEN":
            if random.random() < 0.01:
                logger.info("CircuitBreaker[%s/%s] -> 1%% traffic probe allowed in OPEN state", self.provider, self.model)
                return True
                
            if self._redis_unavailable_for_critical_check() or not self._get_redis():
                import sys
                from config.settings import get_settings
                settings = get_settings()
                if "pytest" in sys.modules or settings.env.lower() in ("production", "prod", "staging"):
                    return False
                return self._fallback_breaker.can_request()

            r = self._get_redis()
            try:
                opened_at_raw = await asyncio.wait_for(r.get(self._opened_at_key), timeout=0.15)
                opened_at = float(opened_at_raw or 0.0)
                now = time.time()
                if opened_at and (now - opened_at) >= float(self.recovery_timeout):
                    await asyncio.wait_for(r.set(self._state_key, "HALF_OPEN", ex=max(self.recovery_timeout, 5)), timeout=0.15)
                    state = "HALF_OPEN"
                else:
                    return False
            except Exception:
                return False
                
        if state == "OPEN":
            return False
            
        # HALF_OPEN: allow exactly one probe via atomic SET NX (or local flag)
        if self._redis_unavailable_for_critical_check() or not self._get_redis():
            import sys
            from config.settings import get_settings
            settings = get_settings()
            if "pytest" in sys.modules or settings.env.lower() in ("production", "prod", "staging"):
                return False
            return self._fallback_breaker.can_request()
            
        r = self._get_redis()
        try:
            acquired = await asyncio.wait_for(
                r.set(self._probe_key, "1", nx=True, ex=self.recovery_timeout),
                timeout=0.15,
            )
            if acquired:
                logger.info("CircuitBreaker[%s/%s] -> HALF_OPEN probe allowed", self.provider, self.model)
            return bool(acquired)
        except Exception:
            return False  # Redis timeout -> fail closed

    async def record_success(self) -> None:
        """Call after a successful upstream request."""
        self._fallback_breaker.record_success()
        
        r = self._get_redis()
        if not r or self._redis_unavailable_for_critical_check():
            return
            
        try:
            res = await asyncio.wait_for(
                r.eval(
                    _RECORD_SUCCESS_LUA,
                    3,
                    self._failures_key,
                    self._state_key,
                    self._successes_key,
                    self.consecutive_success_threshold,
                ),
                timeout=0.25,
            )
            if int(res or 0) == 1:
                await r.delete(self._probe_key)
                await r.delete(self._opened_at_key)
                logger.info("CircuitBreaker[%s/%s] -> CLOSED (success recorded)", self.provider, self.model)
            else:
                logger.info("CircuitBreaker[%s/%s] -> HALF_OPEN (success recorded, waiting for consecutive threshold)", self.provider, self.model)
        except Exception as exc:
            logger.debug("CircuitBreaker[%s/%s] record_success error: %s", self.provider, self.model, exc)

    async def record_failure(self) -> None:
        """Call after a failed upstream request."""
        self._fallback_breaker.record_failure()
            
        r = self._get_redis()
        if not r or self._redis_unavailable_for_critical_check():
            return
            
        try:
            failures = await asyncio.wait_for(
                r.eval(
                    _RECORD_FAILURE_LUA,
                    3,
                    self._failures_key,
                    self._state_key,
                    self._successes_key,
                    self.failure_threshold,
                    self.window,
                    self.recovery_timeout,
                ),
                timeout=0.25,
            )
            # Only set opened_at when circuit actually transitions to OPEN
            if int(failures or 0) >= self.failure_threshold:
                await r.set(self._opened_at_key, str(time.time()), ex=max(self.recovery_timeout, self.window))
            if int(failures or 0) >= self.failure_threshold:
                logger.warning(
                    "CircuitBreaker[%s/%s] -> OPEN after %s failures (threshold=%s)",
                    self.provider,
                    self.model,
                    failures,
                    self.failure_threshold,
                )
        except Exception as exc:
            logger.debug("CircuitBreaker[%s/%s] record_failure error: %s", self.provider, self.model, exc)

    async def get_status(self) -> dict:
        """Return a dict suitable for health/metrics endpoints."""
        r = self._get_redis()
        state = await self._get_state()
        failures = 0
        if r:
            try:
                raw = await asyncio.wait_for(r.get(self._failures_key), timeout=0.15)
                failures = int(raw or 0)
            except Exception:
                pass
        return {
            "provider": self.provider,
            "model": self.model,
            "state": state,
            "failures": failures,
            "failure_threshold": self.failure_threshold,
            "recovery_timeout_s": self.recovery_timeout,
        }


# ── Module-level registry ─────────────────────────────────────
# Drop-in replacement for `_provider_circuits` in llm_service.py.

_registry: dict[str, CircuitBreaker] = {}


def get_circuit_breaker(
    provider: str,
    model: str = "default",
    *,
    failure_threshold: int = 5,
    recovery_timeout: int = 60,
    window: int = 60,
    consecutive_success_threshold: int = 5,
) -> CircuitBreaker:
    """Return (or create) the shared CircuitBreaker for provider/model."""
    key = f"{provider}:{model or 'default'}"
    if key not in _registry:
        _registry[key] = CircuitBreaker(
            provider,
            model=model,
            failure_threshold=failure_threshold,
            recovery_timeout=recovery_timeout,
            window=window,
            consecutive_success_threshold=consecutive_success_threshold,
        )
    return _registry[key]


async def get_all_circuit_breaker_statuses() -> list[dict]:
    """Aggregate status for all registered breakers (for /health or /metrics)."""
    return [await cb.get_status() for cb in _registry.values()]

