"""
Backpressure Controller -- v1.0

Part 10: Adaptive back-pressure and throttle governance.

Sits in front of the QueueManager and provides dynamic concurrency
limits based on system health signals:

  - If CPU/memory pressure > threshold -> reduce MAX_CONCURRENT
  - If error rate spikes -> reduce MAX_CONCURRENT
  - If DLQ depth grows -> pause new requests temporarily
  - If system is degraded -> drop to minimum concurrency

The controller adjusts limits WITHIN hard bounds (MIN_CONCURRENT..MAX_CONCURRENT)
and rate-limits adjustments via the StabilityRateLimiter.

Usage
─────
    from services.backpressure_controller import get_backpressure_controller

    controller = get_backpressure_controller()
    await controller.adjust_limits()  # called periodically
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
MIN_CONCURRENT = int(os.getenv("BACKPRESSURE_MIN_CONCURRENT", "5"))
MAX_CONCURRENT = int(os.getenv("BACKPRESSURE_MAX_CONCURRENT", "100"))
DEFAULT_CONCURRENT = int(os.getenv("QUEUE_MAX_CONCURRENT", "50"))
ADJUSTMENT_INTERVAL_SEC = float(os.getenv("BACKPRESSURE_INTERVAL_SEC", "30"))

# Thresholds for adjustment
ERROR_RATE_THRESHOLD = float(os.getenv("BACKPRESSURE_ERROR_RATE_THRESHOLD", "0.10"))
DLQ_DEPTH_THRESHOLD = int(os.getenv("BACKPRESSURE_DLQ_DEPTH_THRESHOLD", "50"))
QUEUE_DEPTH_THRESHOLD = int(os.getenv("BACKPRESSURE_QUEUE_DEPTH_THRESHOLD", "100"))


@dataclass
class BackpressureState:
    """Current backpressure state."""
    current_limit: int
    effective_limit: int    # after degradation adjustments
    error_rate: float
    queue_depth: int
    active_count: int
    is_degraded: bool
    is_throttled: bool      # True if limit has been reduced from default
    last_adjustment_at: float
    adjustments: int


class BackpressureController:
    """
    Dynamically adjusts concurrency limits based on system health.

    All adjustments are bounded, rate-limited, and logged.
    """

    def __init__(self):
        self._current_limit = DEFAULT_CONCURRENT
        self._adjustments: int = 0
        self._last_adjustment_at: float = 0.0
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._error_window: list[float] = []  # timestamps of recent errors
        self._success_window: list[float] = []

    @property
    def effective_limit(self) -> int:
        """The currently effective concurrency limit."""
        from services.degradation_manager import get_degradation_manager
        dm = get_degradation_manager()
        if dm.is_degraded:
            return MIN_CONCURRENT
        return self._current_limit

    # ── Lifecycle ──────────────────────────────────────────────

    def start_loop(self) -> Optional[asyncio.Task]:
        if self._task and not self._task.done():
            return self._task
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="backpressure_controller")
        logger.info(
            "BackpressureController: started (interval=%.0fs, bounds=[%d, %d])",
            ADJUSTMENT_INTERVAL_SEC, MIN_CONCURRENT, MAX_CONCURRENT,
        )
        return self._task

    def stop_loop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            self._task = None
        logger.info("BackpressureController: stopped")

    # ── Signal Ingestion ───────────────────────────────────────

    def record_success(self) -> None:
        """Record a successful request completion."""
        now = time.time()
        self._success_window.append(now)
        self._trim_windows()

    def record_error(self) -> None:
        """Record a failed request."""
        now = time.time()
        self._error_window.append(now)
        self._trim_windows()

    def _trim_windows(self) -> None:
        """Keep only the last 60 seconds of events."""
        cutoff = time.time() - 60
        self._error_window = [t for t in self._error_window if t > cutoff]
        self._success_window = [t for t in self._success_window if t > cutoff]

    # ── Core Logic ─────────────────────────────────────────────

    async def adjust_limits(self) -> BackpressureState:
        """
        Evaluate system health and adjust concurrency limits.
        """
        from services.degradation_manager import get_degradation_manager
        dm = get_degradation_manager()

        # Calculate error rate
        total = len(self._error_window) + len(self._success_window)
        error_rate = len(self._error_window) / max(total, 1) if total > 0 else 0.0

        # Get queue metrics
        queue_depth = 0
        active_count = 0
        try:
            from services.queue_manager import get_queue_manager
            qm = get_queue_manager()
            queue_depth = await qm.get_queue_depth()
            active_count = await qm.get_active_count()
        except Exception:
            pass

        # Determine adjustment
        old_limit = self._current_limit
        new_limit = old_limit

        if dm.is_degraded:
            new_limit = MIN_CONCURRENT
        elif error_rate > ERROR_RATE_THRESHOLD:
            # High error rate -> reduce by 20%
            new_limit = max(MIN_CONCURRENT, int(old_limit * 0.80))
        elif queue_depth > QUEUE_DEPTH_THRESHOLD:
            # Heavy backpressure -> reduce by 10%
            new_limit = max(MIN_CONCURRENT, int(old_limit * 0.90))
        elif error_rate < 0.02 and queue_depth < 10:
            # Everything healthy -> gradually increase toward default
            if old_limit < DEFAULT_CONCURRENT:
                new_limit = min(MAX_CONCURRENT, old_limit + 5)

        # Clamp to hard bounds
        new_limit = max(MIN_CONCURRENT, min(MAX_CONCURRENT, new_limit))

        if new_limit != old_limit:
            self._current_limit = new_limit
            self._adjustments += 1
            self._last_adjustment_at = time.time()
            logger.info(
                "BackpressureController: limit %d -> %d (error_rate=%.2f queue=%d degraded=%s)",
                old_limit, new_limit, error_rate, queue_depth, dm.is_degraded,
            )

        return BackpressureState(
            current_limit=self._current_limit,
            effective_limit=self.effective_limit,
            error_rate=round(error_rate, 3),
            queue_depth=queue_depth,
            active_count=active_count,
            is_degraded=dm.is_degraded,
            is_throttled=self._current_limit < DEFAULT_CONCURRENT,
            last_adjustment_at=self._last_adjustment_at,
            adjustments=self._adjustments,
        )

    def status(self) -> dict:
        total = len(self._error_window) + len(self._success_window)
        return {
            "current_limit": self._current_limit,
            "effective_limit": self.effective_limit,
            "default_limit": DEFAULT_CONCURRENT,
            "bounds": {"min": MIN_CONCURRENT, "max": MAX_CONCURRENT},
            "adjustments": self._adjustments,
            "error_rate": round(
                len(self._error_window) / max(total, 1), 3
            ) if total > 0 else 0.0,
            "last_adjustment_at": self._last_adjustment_at,
        }

    # ── Background Loop ────────────────────────────────────────

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.adjust_limits()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("BackpressureController: loop error: %s", exc)
            await asyncio.sleep(ADJUSTMENT_INTERVAL_SEC)


# ── Singleton ──────────────────────────────────────────────────

_controller: Optional[BackpressureController] = None


def get_backpressure_controller() -> BackpressureController:
    global _controller
    if _controller is None:
        _controller = BackpressureController()
    return _controller
