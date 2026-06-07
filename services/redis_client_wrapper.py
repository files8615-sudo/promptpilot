"""
Redis Client Wrapper -- System 1: Degradation Modes

Central resilience layer between the application and Redis.
Every Redis-dependent subsystem uses this wrapper instead of
calling Redis directly.

Degradation strategy per subsystem when Redis is unavailable:
- Rate limiter     -> strict in-memory limiter (no fail-open)
- Concurrency guard -> reduce limits by 50% (in-memory counter)
- Cost guardrail    -> assume near-budget (force downgrade to cheap)
- Circuit breaker   -> default OPEN (fail fast against LLM provider)
- Response cache    -> cache miss (proceed without cache)

Health detection:
- Tracks consecutive failures + latency spikes
- Transitions: HEALTHY -> DEGRADED -> UNAVAILABLE
- Auto-recovery: periodic health probe restores HEALTHY state
- Health state shared across all callers via module-level singleton

Architecture note: This is NOT a Redis proxy -- it provides
health signals that individual subsystems use to select their
fallback path. Each subsystem owns its own fallback logic.
"""
from __future__ import annotations

import asyncio
import enum
import logging
import os
import time
from collections import deque
from typing import Any, Callable, Coroutine, Optional, TypeVar

logger = logging.getLogger(__name__)
T = TypeVar("T")


class RedisHealth(enum.Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"          # > 50% of recent calls slow or failed
    UNAVAILABLE = "unavailable"    # 100% recent failures


# ── Configuration ──────────────────────────────────────────────

HEALTH_WINDOW_SIZE = int(os.getenv("REDIS_HEALTH_WINDOW", "20"))
DEGRADED_THRESHOLD = float(os.getenv("REDIS_DEGRADED_THRESHOLD", "0.50"))
UNAVAILABLE_THRESHOLD = float(os.getenv("REDIS_UNAVAILABLE_THRESHOLD", "0.90"))
SLOW_CALL_MS = float(os.getenv("REDIS_SLOW_CALL_MS", "100"))  # >100ms = slow
HEALTH_PROBE_INTERVAL = float(os.getenv("REDIS_HEALTH_PROBE_INTERVAL", "5.0"))
CALL_TIMEOUT = float(os.getenv("REDIS_CALL_TIMEOUT", "0.3"))


class RedisHealthTracker:
    """
    Sliding-window health tracker for the Redis connection.

    Records outcomes (success/failure/slow) in a fixed-size deque.
    Computes health state from the failure ratio in the window.
    """

    def __init__(self, window_size: int = HEALTH_WINDOW_SIZE):
        # Each entry: True = healthy call, False = failed/slow
        self._window: deque[bool] = deque(maxlen=window_size)
        self._state = RedisHealth.HEALTHY
        self._last_state_change = time.monotonic()
        self._consecutive_failures = 0
        self._total_calls = 0
        self._total_failures = 0
        self._lock = asyncio.Lock()
        self._probe_task: Optional[asyncio.Task] = None

    @property
    def state(self) -> RedisHealth:
        return self._state

    @property
    def is_healthy(self) -> bool:
        return self._state == RedisHealth.HEALTHY

    @property
    def is_available(self) -> bool:
        return self._state != RedisHealth.UNAVAILABLE

    def record_success(self, latency_ms: float = 0) -> None:
        """Record a successful Redis call."""
        is_fast = latency_ms < SLOW_CALL_MS
        self._window.append(is_fast)  # slow calls count as partial failure
        self._consecutive_failures = 0
        self._total_calls += 1
        self._recalculate()

    def record_failure(self) -> None:
        """Record a failed Redis call (timeout, connection error, etc)."""
        self._window.append(False)
        self._consecutive_failures += 1
        self._total_calls += 1
        self._total_failures += 1
        self._recalculate()

    def mark_unavailable(self) -> None:
        """Force Redis health to unavailable after an external connection failure."""
        self._window.clear()
        self._window.extend(False for _ in range(self._window.maxlen or 1))
        self._consecutive_failures = max(self._consecutive_failures, len(self._window))
        self._total_calls += len(self._window)
        self._total_failures += len(self._window)
        self._recalculate()

    def _recalculate(self) -> None:
        if not self._window:
            return
        failure_ratio = sum(1 for ok in self._window if not ok) / len(self._window)
        old_state = self._state

        if failure_ratio >= UNAVAILABLE_THRESHOLD:
            self._state = RedisHealth.UNAVAILABLE
        elif failure_ratio >= DEGRADED_THRESHOLD:
            self._state = RedisHealth.DEGRADED
        else:
            self._state = RedisHealth.HEALTHY

        if self._state != old_state:
            self._last_state_change = time.monotonic()
            logger.warning(
                "Redis health: %s -> %s (failure_ratio=%.2f, window=%d)",
                old_state.value, self._state.value, failure_ratio, len(self._window),
            )

    def stats(self) -> dict:
        failure_ratio = (
            sum(1 for ok in self._window if not ok) / len(self._window)
            if self._window else 0.0
        )
        return {
            "state": self._state.value,
            "consecutive_failures": self._consecutive_failures,
            "failure_ratio": round(failure_ratio, 3),
            "window_size": len(self._window),
            "total_calls": self._total_calls,
            "total_failures": self._total_failures,
            "seconds_in_state": round(time.monotonic() - self._last_state_change, 1),
        }


class ResilientRedisWrapper:
    """
    Wraps a Redis async client with health tracking and fallback support.

    Usage:
        wrapper = get_redis_wrapper()

        # Execute a Redis call with automatic timeout + health tracking:
        result = await wrapper.execute(
            lambda r: r.get("my_key"),
            fallback_value=None,
        )

        # Check health before expensive operations:
        if wrapper.health.is_available:
            result = await wrapper.execute(...)
        else:
            # use in-memory fallback
    """

    def __init__(self):
        self.health = RedisHealthTracker()

    async def execute(
        self,
        redis_fn: Callable,
        fallback_value: T = None,
        timeout: float = CALL_TIMEOUT,
        label: str = "redis_call",
    ) -> T:
        """
        Execute a Redis operation with health tracking.

        Parameters
        ----------
        redis_fn        Callable that takes a Redis client and returns a coroutine.
                        Example: lambda r: r.get("key")
        fallback_value  Value to return if Redis is unavailable or the call fails.
        timeout         Per-call timeout in seconds.
        label           For logging/metrics.
        """
        r = self._get_redis()
        if r is None:
            self.health.record_failure()
            return fallback_value

        start = time.monotonic()
        try:
            result = await asyncio.wait_for(redis_fn(r), timeout=timeout)
            elapsed_ms = (time.monotonic() - start) * 1000
            self.health.record_success(elapsed_ms)
            return result
        except asyncio.TimeoutError:
            self.health.record_failure()
            logger.debug("Redis timeout in %s (%.1fms limit)", label, timeout * 1000)
            return fallback_value
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.health.record_failure()
            logger.debug("Redis error in %s: %s", label, exc)
            return fallback_value

    async def execute_pipeline(
        self,
        pipeline_fn: Callable,
        fallback_value: T = None,
        timeout: float = CALL_TIMEOUT,
        label: str = "redis_pipeline",
    ) -> T:
        """Execute a pipelined operation (multiple commands in one RT)."""
        r = self._get_redis()
        if r is None:
            self.health.record_failure()
            return fallback_value

        start = time.monotonic()
        try:
            pipe = r.pipeline()
            pipeline_fn(pipe)
            result = await asyncio.wait_for(pipe.execute(), timeout=timeout)
            elapsed_ms = (time.monotonic() - start) * 1000
            self.health.record_success(elapsed_ms)
            return result
        except asyncio.TimeoutError:
            self.health.record_failure()
            return fallback_value
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.health.record_failure()
            logger.debug("Redis pipeline error in %s: %s", label, exc)
            return fallback_value

    async def execute_lua(
        self,
        script: str,
        num_keys: int,
        *args,
        fallback_value: T = None,
        timeout: float = CALL_TIMEOUT,
        label: str = "redis_lua",
    ) -> T:
        """Execute a Lua script with health tracking."""
        r = self._get_redis()
        if r is None:
            self.health.record_failure()
            return fallback_value

        start = time.monotonic()
        try:
            result = await asyncio.wait_for(
                r.eval(script, num_keys, *args),
                timeout=timeout,
            )
            elapsed_ms = (time.monotonic() - start) * 1000
            self.health.record_success(elapsed_ms)
            return result
        except asyncio.TimeoutError:
            self.health.record_failure()
            return fallback_value
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.health.record_failure()
            logger.debug("Redis Lua error in %s: %s", label, exc)
            return fallback_value

    def get_raw_client(self):
        """Direct access to raw Redis client (for code that manages its own error handling)."""
        return self._get_redis()

    def has_client(self) -> bool:
        """Return whether a Redis client is currently available from shared state."""
        return self._get_redis() is not None

    @staticmethod
    def _get_redis():
        try:
            from shared_state import get_cache_redis_client
            return get_cache_redis_client()
        except Exception:
            return None

    def get_fallback_strategy(self, subsystem: str) -> dict:
        """
        Return the fallback strategy for a subsystem based on current health.

        Subsystem-specific degradation:
        - rate_limiter:      strict in-memory bucket (no open permit)
        - concurrency_guard: reduce limits by 50%
        - cost_guardrail:    assume near-budget (force cheap model)
        - circuit_breaker:   default OPEN (fail fast)
        - cache:             cache miss (proceed without)
        """
        state = self.health.state

        strategies = {
            "rate_limiter": {
                RedisHealth.HEALTHY:     {"mode": "redis",     "action": "normal"},
                RedisHealth.DEGRADED:    {"mode": "hybrid",    "action": "in_memory_primary_redis_backup"},
                RedisHealth.UNAVAILABLE: {"mode": "in_memory", "action": "strict_local_limiter"},
            },
            "concurrency_guard": {
                RedisHealth.HEALTHY:     {"mode": "redis",     "limit_pct": 100},
                RedisHealth.DEGRADED:    {"mode": "redis",     "limit_pct": 75},
                RedisHealth.UNAVAILABLE: {"mode": "in_memory", "limit_pct": 50},
            },
            "cost_guardrail": {
                RedisHealth.HEALTHY:     {"mode": "redis",  "assume_budget_pct": 0},
                RedisHealth.DEGRADED:    {"mode": "redis",  "assume_budget_pct": 50},
                RedisHealth.UNAVAILABLE: {"mode": "offline", "assume_budget_pct": 90,
                                          "force_tier": "cheap", "force_max_tokens": 300},
            },
            "circuit_breaker": {
                RedisHealth.HEALTHY:     {"mode": "redis",   "default_state": "CLOSED"},
                RedisHealth.DEGRADED:    {"mode": "redis",   "default_state": "CLOSED"},
                RedisHealth.UNAVAILABLE: {"mode": "offline", "default_state": "OPEN"},
            },
            "cache": {
                RedisHealth.HEALTHY:     {"mode": "redis",   "action": "normal"},
                RedisHealth.DEGRADED:    {"mode": "redis",   "action": "read_only"},
                RedisHealth.UNAVAILABLE: {"mode": "offline", "action": "miss"},
            },
            "analytics": {
                RedisHealth.HEALTHY:     {"mode": "redis",   "action": "normal"},
                RedisHealth.DEGRADED:    {"mode": "async",   "action": "best_effort"},
                RedisHealth.UNAVAILABLE: {"mode": "offline", "action": "degraded"},
            },
        }

        subsystem_map = strategies.get(subsystem, {})
        return subsystem_map.get(state, {"mode": "offline", "action": "miss"})

    def should_fail_closed(self, subsystem: str) -> bool:
        """
        Return True for critical Redis-backed gates that must deny when Redis
        cannot provide a trustworthy answer.
        """
        if subsystem != "circuit_breaker":
            return False
        strategy = self.get_fallback_strategy(subsystem)
        return strategy.get("default_state") == "OPEN" or not self.has_client()

    def should_degrade_noncritical(self, subsystem: str) -> bool:
        """Return True when a noncritical Redis user should miss/drop instead of raising."""
        strategy = self.get_fallback_strategy(subsystem)
        return strategy.get("mode") == "offline" and not self.should_fail_closed(subsystem)


# ── In-memory fallback rate limiter ────────────────────────────

class InMemoryTokenBucket:
    """
    Local per-pod token bucket for rate limiting when Redis is down.
    STRICT: lower limits than Redis-backed (since it's per-pod, not global).

    Limits are divided by expected pod count to approximate global behaviour.
    With 20 pods and a free tier of 1 RPS: each pod allows 0.05 RPS ≈ 1 per 20s.
    """

    def __init__(self, rate: float = 0.1, burst: float = 2.0):
        self._rate = rate
        self._burst = burst
        self._buckets: dict[str, tuple[float, float]] = {}  # key -> (tokens, last_ts)
        self._lock = asyncio.Lock()

    async def check(self, key: str) -> tuple[bool, int]:
        """Returns (allowed, remaining_tokens)."""
        async with self._lock:
            now = time.monotonic()
            tokens, last_ts = self._buckets.get(key, (self._burst, now))

            elapsed = now - last_ts
            tokens = min(self._burst, tokens + elapsed * self._rate)

            if tokens >= 1.0:
                tokens -= 1.0
                self._buckets[key] = (tokens, now)
                return True, int(tokens)
            else:
                self._buckets[key] = (tokens, now)
                return False, 0

    def cleanup_stale(self, max_age_secs: float = 300) -> int:
        """Remove entries not accessed in max_age_secs. Call periodically."""
        now = time.monotonic()
        stale = [k for k, (_, ts) in self._buckets.items() if now - ts > max_age_secs]
        for k in stale:
            del self._buckets[k]
        return len(stale)


# ── Module-level singleton ─────────────────────────────────────

_wrapper: Optional[ResilientRedisWrapper] = None
_local_limiter: Optional[InMemoryTokenBucket] = None


def get_redis_wrapper() -> ResilientRedisWrapper:
    global _wrapper
    if _wrapper is None:
        _wrapper = ResilientRedisWrapper()
    return _wrapper


def get_local_limiter() -> InMemoryTokenBucket:
    global _local_limiter
    if _local_limiter is None:
        # Strict: 0.1 tokens/sec, burst 2 -- split across ~20 pods
        _local_limiter = InMemoryTokenBucket(rate=0.1, burst=2.0)
    return _local_limiter

def get_redis():
    """Return the raw redis client for legacy or direct access."""
    return get_redis_wrapper().get_raw_client()
