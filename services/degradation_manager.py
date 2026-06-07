"""
Global Degradation Manager -- v1.0

Single source of truth for system-wide health state.

When Redis is unavailable this manager:
  - Activates DEGRADED mode (once, not on every probe)
  - Exposes a read-only boolean API consumed by every subsystem
  - Restores HEALTHY mode once Redis answers successfully
  - Emits structured log entries so monitoring can alert

Degraded-mode effects (enforced by callers, not this module):
  ┌──────────────────────┬────────────────────────────────┐
  │ Subsystem            │ Degraded behaviour             │
  ├──────────────────────┼────────────────────────────────┤
  │ Semantic cache       │ Disabled -- all cache MISS      │
  │ Adaptive router      │ Static routing only            │
  │ Feedback-loop tuner  │ Tuning suspended               │
  │ Policy engine        │ Uses in-process defaults       │
  │ Idempotency          │ Key enforcement relaxed        │
  └──────────────────────┴────────────────────────────────┘

Usage
-----
    from services.degradation_manager import get_degradation_manager

    dm = get_degradation_manager()
    if dm.is_degraded:
        # skip Redis-dependent work
        return safe_default_value

    # also useful as a guard:
    dm.require_healthy("semantic_cache")   # raises RuntimeError if degraded

Integration
-----------
Call `start_health_probe()` from application lifespan startup.
Call `stop_health_probe()` from application lifespan shutdown.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Optional

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
PROBE_INTERVAL_HEALTHY = float(os.getenv("DEGRADATION_PROBE_INTERVAL_HEALTHY", "10"))   # s
PROBE_INTERVAL_DEGRADED = float(os.getenv("DEGRADATION_PROBE_INTERVAL_DEGRADED", "5"))  # s
PROBE_TIMEOUT = float(os.getenv("DEGRADATION_PROBE_TIMEOUT", "1.5"))                    # s
# Require 5 consecutive probe failures before entering degraded mode (was 3).
# This prevents transient timeouts (cold Redis, short blip) from triggering
# a full degradation event during local development.
FAILURES_TO_DEGRADE = int(os.getenv("DEGRADATION_FAILURES_TO_DEGRADE", "5"))
# A single successful probe is enough to exit degraded mode immediately.
SUCCESSES_TO_RECOVER = int(os.getenv("DEGRADATION_SUCCESSES_TO_RECOVER", "1"))
PROBE_KEY = "sys:health:probe"


class DegradationManager:
    """
    Tracks system-wide Redis health and exposes a single `is_degraded` flag.

    Thread-safe (asyncio single-threaded model); the flag is read from many
    coroutines but only ever written by the probe loop.
    """

    def __init__(self) -> None:
        self._degraded: bool = False
        self._consecutive_failures: int = 0
        self._consecutive_successes: int = 0
        self._degraded_since: Optional[float] = None
        self._last_probe_at: float = 0.0
        self._probe_task: Optional[asyncio.Task] = None
        self._degradation_count: int = 0   # how many times we've degraded this session
        self._recovery_count: int = 0

    # ── Public API ─────────────────────────────────────────────

    @property
    def is_degraded(self) -> bool:
        """True when Redis is unavailable and safe-defaults should be used."""
        return self._degraded

    @property
    def is_healthy(self) -> bool:
        return not self._degraded

    def require_healthy(self, subsystem: str = "unknown") -> None:
        """
        Raise RuntimeError if degraded.
        Use in paths where callers must explicitly handle the fallback.
        """
        if self._degraded:
            raise RuntimeError(
                f"DegradationManager: {subsystem} requires Redis which is currently unavailable"
            )

    def status(self) -> dict:
        """Machine-readable status for health endpoints and governance dashboard."""
        return {
            "degraded": self._degraded,
            "consecutive_failures": self._consecutive_failures,
            "consecutive_successes": self._consecutive_successes,
            "degraded_since": self._degraded_since,
            "degradation_count_session": self._degradation_count,
            "recovery_count_session": self._recovery_count,
            "last_probe_at": self._last_probe_at,
        }

    # ── Lifecycle ──────────────────────────────────────────────

    def start_health_probe(self) -> asyncio.Task:
        """Start background probe loop. Call from app lifespan startup."""
        if self._probe_task is None or self._probe_task.done():
            self._probe_task = asyncio.create_task(
                self._probe_loop(), name="degradation_health_probe"
            )
            logger.info(
                "DegradationManager: health probe started "
                "(interval_healthy=%.0fs, interval_degraded=%.0fs, timeout=%.1fs)",
                PROBE_INTERVAL_HEALTHY, PROBE_INTERVAL_DEGRADED, PROBE_TIMEOUT,
            )
        return self._probe_task

    def stop_health_probe(self) -> None:
        """Cancel background probe loop. Call from app lifespan shutdown."""
        if self._probe_task and not self._probe_task.done():
            self._probe_task.cancel()
            self._probe_task = None
            logger.info("DegradationManager: health probe stopped")

    # ── Probe logic ────────────────────────────────────────────

    async def _probe_loop(self) -> None:
        while True:
            interval = PROBE_INTERVAL_DEGRADED if self._degraded else PROBE_INTERVAL_HEALTHY
            await asyncio.sleep(interval)
            await self._run_probe()

    async def _run_probe(self) -> None:
        self._last_probe_at = time.time()
        success = await self._ping_redis()

        if success:
            self._consecutive_failures = 0
            self._consecutive_successes += 1
            if self._degraded and self._consecutive_successes >= SUCCESSES_TO_RECOVER:
                self._recover()
        else:
            self._consecutive_successes = 0
            self._consecutive_failures += 1
            if not self._degraded and self._consecutive_failures >= FAILURES_TO_DEGRADE:
                self._degrade()

    async def _ping_redis(self) -> bool:
        """Return True if Redis responds to a lightweight PING within timeout."""
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            wrapper = get_redis_wrapper()
            r = wrapper.get_raw_client()
            if r is None:
                return False
            await asyncio.wait_for(r.set(PROBE_KEY, "1", ex=30), timeout=PROBE_TIMEOUT)
            return True
        except Exception as exc:
            logger.debug("DegradationManager: probe failed: %s", exc)
            return False

    def _degrade(self) -> None:
        self._degraded = True
        self._degraded_since = time.time()
        self._degradation_count += 1
        logger.warning(
            "DegradationManager: DEGRADED MODE ACTIVATED "
            "(failures=%d session_degradations=%d) -- "
            "cache disabled, tuning suspended, adaptive routing frozen",
            self._consecutive_failures,
            self._degradation_count,
        )

    def _recover(self) -> None:
        self._degraded = False
        duration = time.time() - (self._degraded_since or time.time())
        self._degraded_since = None
        self._recovery_count += 1
        logger.warning(
            "DegradationManager: RECOVERED after %.1fs "
            "(session_recoveries=%d) -- resuming normal operation",
            duration,
            self._recovery_count,
        )


# ── Singleton ──────────────────────────────────────────────────
_degradation_manager: Optional[DegradationManager] = None


def get_degradation_manager() -> DegradationManager:
    global _degradation_manager
    if _degradation_manager is None:
        _degradation_manager = DegradationManager()
    return _degradation_manager
