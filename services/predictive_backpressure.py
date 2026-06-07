"""
Predictive Backpressure Controller -- v1.0

Part 5: Control-theory based damping and predictive throttling.

Replaces reactive-only backpressure with a PID controller + trend prediction.

Standard backpressure is REACTIVE:
  -> error rate spikes -> reduce limit -> too late, queue already saturated

Predictive backpressure is PROACTIVE:
  -> error rate TREND shows upward slope -> reduce limit preemptively
  -> error rate TREND shows downward slope -> recover faster

PID Controller Components:
  P (Proportional): react to current error rate vs target
  I (Integral):     accumulated error over time (anti-windup bounded)
  D (Derivative):   rate of change (damping -- prevents oscillation)

Key Properties:
  - Smooth, oscillation-free adjustments
  - Predictive trend detection (act BEFORE failure)
  - Anti-windup integral clamping
  - Monotonic recovery (no ping-pong between limits)

Usage
─────
    from services.predictive_backpressure import get_predictive_backpressure

    pb = get_predictive_backpressure()
    pb.start_loop()
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import time
from collections import deque
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
TARGET_ERROR_RATE = float(os.getenv("PB_TARGET_ERROR_RATE", "0.05"))        # 5% target
KP = float(os.getenv("PB_KP", "0.4"))                                      # proportional gain
KI = float(os.getenv("PB_KI", "0.05"))                                     # integral gain
KD = float(os.getenv("PB_KD", "0.15"))                                     # derivative gain
INTEGRAL_CLAMP = float(os.getenv("PB_INTEGRAL_CLAMP", "50.0"))             # anti-windup
MIN_CONCURRENT = int(os.getenv("BACKPRESSURE_MIN_CONCURRENT", "5"))
MAX_CONCURRENT = int(os.getenv("BACKPRESSURE_MAX_CONCURRENT", "100"))
DEFAULT_CONCURRENT = int(os.getenv("QUEUE_MAX_CONCURRENT", "50"))
INTERVAL_SEC = float(os.getenv("PB_INTERVAL_SEC", "10.0"))                 # faster than reactive
TREND_WINDOW = int(os.getenv("PB_TREND_WINDOW", "12"))                     # 12 data points for trend
DAMPING_FACTOR = float(os.getenv("PB_DAMPING_FACTOR", "0.7"))              # 0-1, higher = smoother
RECOVERY_STEP = int(os.getenv("PB_RECOVERY_STEP", "3"))                    # max +3 per cycle


@dataclass
class PredictiveState:
    """State snapshot of the predictive backpressure controller."""
    current_limit: int
    target_error_rate: float
    measured_error_rate: float
    error_rate_trend: float          # derivative: +ve = worsening, -ve = improving
    predicted_error_rate: float      # error_rate + trend extrapolation
    p_term: float
    i_term: float
    d_term: float
    control_output: float
    is_preemptive: bool              # True if acting on prediction, not measurement
    adjustments: int
    timestamp: float


class PredictiveBackpressure:
    """
    PID-controlled predictive backpressure.

    Combines control theory with trend detection to proactively
    prevent saturation while maintaining smooth, oscillation-free behavior.
    """

    def __init__(self):
        self._current_limit: int = DEFAULT_CONCURRENT
        self._integral: float = 0.0
        self._last_error: float = 0.0
        self._adjustments: int = 0
        self._history: deque[float] = deque(maxlen=TREND_WINDOW)
        self._task: Optional[asyncio.Task] = None
        self._running = False

        # Error/success windows
        self._error_window: list[float] = []
        self._success_window: list[float] = []

    @property
    def effective_limit(self) -> int:
        return self._current_limit

    # ── Signal Ingestion ───────────────────────────────────────

    def record_success(self) -> None:
        self._success_window.append(time.time())
        self._trim_windows()

    def record_error(self) -> None:
        self._error_window.append(time.time())
        self._trim_windows()

    def _trim_windows(self) -> None:
        cutoff = time.time() - 120  # 2-minute window (longer for trend)
        self._error_window = [t for t in self._error_window if t > cutoff]
        self._success_window = [t for t in self._success_window if t > cutoff]

    # ── Lifecycle ──────────────────────────────────────────────

    def start_loop(self) -> Optional[asyncio.Task]:
        if self._task and not self._task.done():
            return self._task
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="predictive_backpressure")
        logger.info(
            "PredictiveBackpressure: started (P=%.2f I=%.2f D=%.2f target=%.2f)",
            KP, KI, KD, TARGET_ERROR_RATE,
        )
        return self._task

    def stop_loop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.compute_adjustment()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("PredictiveBackpressure: loop error: %s", exc)
            await asyncio.sleep(INTERVAL_SEC)

    # ── PID Controller ─────────────────────────────────────────

    async def compute_adjustment(self) -> PredictiveState:
        """Run one PID cycle with phase lag compensation."""
        # Measure current error rate
        total = len(self._error_window) + len(self._success_window)
        measured_error = (
            len(self._error_window) / max(total, 1) if total > 0 else 0.0
        )

        # Record to history for trend
        self._history.append(measured_error)

        # Compute trend (derivative of error rate over time)
        trend = self._compute_trend()

        # ── Phase Lag Compensation (Part 6 v3.2) ──────────────
        # Compensate for measurement delay before PID computation
        compensated_error = measured_error
        phase_compensated = False
        try:
            from services.phase_lag_compensator import get_phase_lag_compensator
            plc = get_phase_lag_compensator()
            result = plc.compensate(
                signal_type="error_rate",
                measured_value=measured_error,
                trend_slope=trend,
                target_value=TARGET_ERROR_RATE,
            )
            compensated_error = result.predicted_value
            phase_compensated = True
        except ImportError:
            pass

        predicted_error = compensated_error if phase_compensated else (
            measured_error + trend * 3
        )
        predicted_error = max(0.0, min(1.0, predicted_error))

        # Use predicted error if trend is upward (preemptive)
        effective_error = predicted_error if trend > 0.001 else compensated_error
        is_preemptive = trend > 0.001

        # ── Equilibrium Bias (Part 5 v3.2) ─────────────────────
        # Pull toward equilibrium target if available
        try:
            from services.equilibrium_controller import get_equilibrium_controller
            ec = get_equilibrium_controller()
            # The equilibrium controller's target error rate may have adapted
            eq_target = ec._equilibrium.error_rate
            if abs(eq_target - TARGET_ERROR_RATE) > 0.001:
                # Blend PID target with equilibrium target (80/20)
                effective_target = TARGET_ERROR_RATE * 0.8 + eq_target * 0.2
            else:
                effective_target = TARGET_ERROR_RATE
        except ImportError:
            effective_target = TARGET_ERROR_RATE

        # PID terms
        error = effective_error - effective_target

        # Proportional
        p_term = KP * error

        # Integral (with anti-windup)
        self._integral += error * INTERVAL_SEC
        self._integral = max(-INTEGRAL_CLAMP, min(INTEGRAL_CLAMP, self._integral))
        i_term = KI * self._integral

        # Derivative (with damping)
        derivative = (error - self._last_error) / max(INTERVAL_SEC, 0.1)
        d_term = KD * derivative * DAMPING_FACTOR
        self._last_error = error

        # Control output (positive = reduce limit, negative = increase limit)
        control_output = p_term + i_term + d_term

        # Apply to concurrency limit
        old_limit = self._current_limit
        delta = -int(round(control_output * DEFAULT_CONCURRENT))

        # Clamp delta for smooth transitions
        if delta > 0:
            delta = min(delta, RECOVERY_STEP)
        elif delta < 0:
            delta = max(delta, -int(DEFAULT_CONCURRENT * 0.2))  # max 20% reduction per cycle

        new_limit = max(MIN_CONCURRENT, min(MAX_CONCURRENT, old_limit + delta))

        if new_limit != old_limit:
            self._current_limit = new_limit
            self._adjustments += 1
            logger.info(
                "PredictiveBackpressure: %d -> %d (err=%.3f comp=%.3f pred=%.3f "
                "trend=%+.4f p=%.3f i=%.3f d=%.3f phase_comp=%s)",
                old_limit, new_limit, measured_error, compensated_error,
                predicted_error, trend,
                p_term, i_term, d_term, phase_compensated,
            )

        return PredictiveState(
            current_limit=self._current_limit,
            target_error_rate=effective_target,
            measured_error_rate=round(measured_error, 4),
            error_rate_trend=round(trend, 6),
            predicted_error_rate=round(predicted_error, 4),
            p_term=round(p_term, 4),
            i_term=round(i_term, 4),
            d_term=round(d_term, 4),
            control_output=round(control_output, 4),
            is_preemptive=is_preemptive,
            adjustments=self._adjustments,
            timestamp=time.time(),
        )

    def _compute_trend(self) -> float:
        """
        Compute error rate trend using least-squares linear regression.
        Returns the slope (positive = worsening).
        """
        n = len(self._history)
        if n < 3:
            return 0.0

        points = list(self._history)
        x_mean = (n - 1) / 2.0
        y_mean = sum(points) / n

        numerator = 0.0
        denominator = 0.0
        for i, y in enumerate(points):
            numerator += (i - x_mean) * (y - y_mean)
            denominator += (i - x_mean) ** 2

        if denominator < 0.0001:
            return 0.0

        return numerator / denominator

    def status(self) -> dict:
        total = len(self._error_window) + len(self._success_window)
        measured = len(self._error_window) / max(total, 1) if total > 0 else 0.0
        trend = self._compute_trend()
        return {
            "current_limit": self._current_limit,
            "default_limit": DEFAULT_CONCURRENT,
            "bounds": {"min": MIN_CONCURRENT, "max": MAX_CONCURRENT},
            "target_error_rate": TARGET_ERROR_RATE,
            "measured_error_rate": round(measured, 4),
            "error_rate_trend": round(trend, 6),
            "predicted_error_rate": round(max(0, measured + trend * 3), 4),
            "integral_accumulator": round(self._integral, 3),
            "adjustments": self._adjustments,
            "pid_gains": {"P": KP, "I": KI, "D": KD},
            "damping_factor": DAMPING_FACTOR,
            "history_depth": len(self._history),
        }


# ── Singleton ──────────────────────────────────────────────────

_pb: Optional[PredictiveBackpressure] = None


def get_predictive_backpressure() -> PredictiveBackpressure:
    global _pb
    if _pb is None:
        _pb = PredictiveBackpressure()
    return _pb
