"""
autonomous_orchestration/scheduler/congestion_detector.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Predictive queue congestion detector with EWMA and hysteresis.

Monitors queue depth every 500ms. Uses EWMA to smooth noisy readings
and predict when the queue will become saturated. Implements hysteresis
to prevent oscillation between backpressure-on and backpressure-off states.

Emits to NATS:
  ``queue.backpressure.active``   — when congestion detected
  ``queue.backpressure.cleared``  — when congestion resolves

Backpressure levels:
  CLEAR     — queue < 70% of ceiling
  ELEVATED  — queue 70-85% of ceiling  (warn, reduce intake rate by 25%)
  CRITICAL  — queue 85-95% of ceiling  (alert, reduce intake by 75%)
  SATURATED — queue > 95% of ceiling   (stop all non-CRITICAL submissions)
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_POLL_INTERVAL_SEC = 0.5
_EWMA_ALPHA = 0.2
_CEILING = int(os.getenv("QUEUE_CEILING", "10000"))
_HYSTERESIS_RECOVERY = 0.65   # Must drop below 65% before clearing


class BackpressureLevel(str, Enum):
    CLEAR     = "clear"
    ELEVATED  = "elevated"
    CRITICAL  = "critical"
    SATURATED = "saturated"


@dataclass
class CongestionState:
    level: BackpressureLevel = BackpressureLevel.CLEAR
    queue_depth: int = 0
    ewma_depth: float = 0.0
    fill_ratio: float = 0.0
    predicted_fill_ratio_30s: float = 0.0
    intake_multiplier: float = 1.0   # 1.0 = full speed, 0.0 = stop
    last_transition: float = 0.0
    transitions_per_hour: float = 0.0


class CongestionDetector:
    """
    Predictive queue congestion detector.

    Usage::

        detector = CongestionDetector(redis_client, nats_client)
        asyncio.create_task(detector.start())
        state = detector.get_state()
        if state.level == BackpressureLevel.SATURATED:
            # Reject new batch submissions
    """

    QUEUE_KEYS = {
        "standard": "scheduler:queue:standard",
        "batch":    "scheduler:queue:batch",
    }

    def __init__(self, redis_client=None, nats_client=None):
        self._redis = redis_client
        self._nats = nats_client
        self._state = CongestionState()
        self._ewma: float = 0.0
        self._prev_ewma: float = 0.0
        self._running = False
        self._transitions: int = 0
        self._hour_start: float = time.time()

    async def start(self) -> None:
        self._running = True
        logger.info(f"CongestionDetector: Monitoring queue (ceiling={_CEILING})")
        while self._running:
            try:
                await self._tick()
            except Exception as exc:
                logger.error(f"CongestionDetector tick error: {exc}")
            await asyncio.sleep(_POLL_INTERVAL_SEC)

    async def _tick(self) -> None:
        depth = await self._get_total_queue_depth()
        self._update_ewma(depth)
        new_level = self._compute_level()
        predicted = self._predict_fill_ratio(horizon_sec=30)
        intake_mult = self._level_to_intake_multiplier(new_level)

        prev_level = self._state.level
        self._state.queue_depth = depth
        self._state.ewma_depth = round(self._ewma, 1)
        self._state.fill_ratio = round(depth / max(_CEILING, 1), 4)
        self._state.predicted_fill_ratio_30s = round(predicted, 4)
        self._state.intake_multiplier = intake_mult

        if new_level != prev_level:
            self._state.level = new_level
            self._state.last_transition = time.time()
            self._transitions += 1
            await self._emit_state_change(prev_level, new_level)
            logger.warning(
                f"CongestionDetector: {prev_level} → {new_level} "
                f"[depth={depth}, fill={self._state.fill_ratio:.2%}]"
            )

        # Hourly transition rate
        elapsed_h = (time.time() - self._hour_start) / 3600
        self._state.transitions_per_hour = (
            self._transitions / max(elapsed_h, 0.001)
        )

    async def _get_total_queue_depth(self) -> int:
        if self._redis is None:
            return 0
        try:
            total = 0
            for key in self.QUEUE_KEYS.values():
                count = await self._redis.zcard(key)
                total += (count or 0)
            return total
        except Exception:
            return 0

    def _update_ewma(self, depth: int) -> None:
        self._prev_ewma = self._ewma
        self._ewma = _EWMA_ALPHA * depth + (1 - _EWMA_ALPHA) * self._ewma

    def _compute_level(self) -> BackpressureLevel:
        """Apply hysteresis: higher threshold to enter, lower to exit."""
        fill = self._ewma / max(_CEILING, 1)
        current = self._state.level

        if fill > 0.95:
            return BackpressureLevel.SATURATED
        elif fill > 0.85:
            if current == BackpressureLevel.SATURATED and fill < _HYSTERESIS_RECOVERY:
                return BackpressureLevel.CRITICAL
            return BackpressureLevel.CRITICAL
        elif fill > 0.70:
            if current in (BackpressureLevel.CRITICAL, BackpressureLevel.SATURATED) and fill < _HYSTERESIS_RECOVERY:
                return BackpressureLevel.ELEVATED
            return BackpressureLevel.ELEVATED
        else:
            if current != BackpressureLevel.CLEAR and fill > _HYSTERESIS_RECOVERY:
                return current  # Hysteresis: stay in current level
            return BackpressureLevel.CLEAR

    def _predict_fill_ratio(self, horizon_sec: float) -> float:
        """
        Linear prediction: project EWMA trend forward by horizon_sec.
        Rate estimated from EWMA delta over last two ticks.
        """
        delta_per_sec = (self._ewma - self._prev_ewma) / _POLL_INTERVAL_SEC
        predicted_depth = max(0, self._ewma + delta_per_sec * horizon_sec)
        return predicted_depth / max(_CEILING, 1)

    @staticmethod
    def _level_to_intake_multiplier(level: BackpressureLevel) -> float:
        return {
            BackpressureLevel.CLEAR:     1.00,
            BackpressureLevel.ELEVATED:  0.75,
            BackpressureLevel.CRITICAL:  0.25,
            BackpressureLevel.SATURATED: 0.00,
        }[level]

    async def _emit_state_change(
        self, prev: BackpressureLevel, new: BackpressureLevel
    ) -> None:
        if self._nats is None:
            return
        try:
            subject = (
                "queue.backpressure.active"
                if new != BackpressureLevel.CLEAR
                else "queue.backpressure.cleared"
            )
            await self._nats.publish(subject, {
                "previous_level": prev.value,
                "new_level": new.value,
                "queue_depth": self._state.queue_depth,
                "fill_ratio": self._state.fill_ratio,
                "predicted_fill_30s": self._state.predicted_fill_ratio_30s,
                "intake_multiplier": self._state.intake_multiplier,
                "timestamp": time.time(),
            })
        except Exception as exc:
            logger.error(f"CongestionDetector: NATS publish failed: {exc}")

    def get_state(self) -> CongestionState:
        return self._state

    def should_accept(self, tier: str = "standard") -> bool:
        """Return True if new submissions should be accepted for this tier."""
        level = self._state.level
        if tier == "critical":
            return True  # CRITICAL tier always accepted
        if tier == "batch" and level != BackpressureLevel.CLEAR:
            return False  # Batch paused on any congestion
        return level != BackpressureLevel.SATURATED

    def stop(self) -> None:
        self._running = False
