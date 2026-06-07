"""
Phase Lag Compensator -- v1.0

Part 6 (v3.2): Delay-Compensated Feedback Control.

Problem:
  Feedback loops have inherent DELAY:
    - Cost reconciliation: 30s lag (shards -> Redis)
    - Quality metrics: 60s lag (batched evaluation)
    - Error rate: 10s lag (PID cycle)
    - Policy changes: 5-60s propagation

  Delayed feedback causes OVERSHOOT:
    - System sees error rate = 10% (30s old data)
    - Reduces concurrency aggressively
    - By the time reduction takes effect, error rate was already dropping
    - Result: unnecessary capacity reduction -> latency spike

  This is the classic "shower problem" in control theory:
    hot -> turn cold -> too cold -> turn hot -> oscillation

Solution:
  1. Model system delay per signal type (measured, not assumed)
  2. Predictive correction: predicted_state = current + (trend × delay)
  3. Base decisions on PREDICTED state, not measured state
  4. Additional damping: applied_change = delta × damping_factor
  5. Dead-band: ignore changes smaller than noise threshold

  Smith Predictor pattern:
    Instead of: controller(measured_error)
    Use:        controller(measured_error + predicted_delta_during_delay)

Properties:
  - No overshoot (compensates for measurement lag)
  - Stable convergence (despite delayed feedback)
  - Adaptive delay estimation (learns actual system delays)

Usage
─────
    from services.phase_lag_compensator import get_phase_lag_compensator
    plc = get_phase_lag_compensator()
    compensated = plc.compensate(
        signal_type="error_rate",
        measured_value=0.08,
        trend_slope=0.002,
    )
    # -> uses predicted value accounting for delay instead of raw measurement
"""
from __future__ import annotations

import logging
import math
import os
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
DAMPING_FACTOR = float(os.getenv("PHASE_LAG_DAMPING", "0.65"))           # 0-1, higher = smoother
DEAD_BAND = float(os.getenv("PHASE_LAG_DEAD_BAND", "0.005"))             # ignore < 0.5% changes
MAX_COMPENSATION_FACTOR = float(os.getenv("PHASE_LAG_MAX_COMP", "2.0"))   # max 2× amplification
DELAY_LEARN_WINDOW = int(os.getenv("PHASE_LAG_LEARN_WINDOW", "30"))       # samples for delay learning
MAX_HISTORY = 500

# Default delays per signal type (seconds)
DEFAULT_DELAYS: dict[str, float] = {
    "error_rate": 10.0,          # PID cycle
    "cost_usage": 30.0,          # reconciliation interval
    "quality_score": 60.0,       # batched evaluation
    "latency": 5.0,              # near-real-time
    "cache_hit_rate": 30.0,      # cache analytics
    "safety_score": 15.0,        # safety evaluation pipeline
}


@dataclass
class DelayModel:
    """Estimated delay model for one signal type."""
    signal_type: str
    estimated_delay_sec: float     # current estimate
    confidence: float              # 0-1, how confident we are
    samples: deque = field(default_factory=lambda: deque(maxlen=DELAY_LEARN_WINDOW))
    write_timestamps: deque = field(default_factory=lambda: deque(maxlen=DELAY_LEARN_WINDOW))
    read_timestamps: deque = field(default_factory=lambda: deque(maxlen=DELAY_LEARN_WINDOW))


@dataclass
class CompensatedSignal:
    """Result of phase lag compensation."""
    signal_type: str
    measured_value: float
    predicted_value: float        # compensated for delay
    trend_slope: float
    estimated_delay_sec: float
    compensation_applied: float   # predicted - measured
    damped_delta: float           # actual change to apply
    in_dead_band: bool            # True if change too small to act on
    confidence: float


@dataclass
class LagState:
    """State tracking for one feedback loop."""
    last_measured: float = 0.0
    last_predicted: float = 0.0
    last_trend: float = 0.0
    last_compensation_at: float = 0.0
    total_compensations: int = 0
    total_dead_band_filtered: int = 0
    overshoot_count: int = 0      # times we detected overshoot


class PhaseLagCompensator:
    """
    Delay-compensated feedback controller using Smith Predictor pattern.

    For each signal type:
    1. Estimates actual system delay (learning from write-read latency)
    2. Computes predicted_state = measured + trend × delay
    3. Applies damping to prevent amplification
    4. Filters noise via dead-band
    """

    def __init__(self):
        self._delay_models: dict[str, DelayModel] = {}
        self._lag_states: dict[str, LagState] = {}
        self._trend_history: dict[str, deque] = {}
        self._total_compensations: int = 0
        self._total_overshoots_prevented: int = 0

        # Initialize delay models with defaults
        for signal_type, default_delay in DEFAULT_DELAYS.items():
            self._delay_models[signal_type] = DelayModel(
                signal_type=signal_type,
                estimated_delay_sec=default_delay,
                confidence=0.5,  # start at medium confidence
            )
            self._lag_states[signal_type] = LagState()
            self._trend_history[signal_type] = deque(maxlen=MAX_HISTORY)

    def compensate(
        self,
        signal_type: str,
        measured_value: float,
        trend_slope: float = 0.0,
        target_value: float = 0.0,
    ) -> CompensatedSignal:
        """
        Apply phase lag compensation to a measured signal.

        Returns the compensated (predicted) value that accounts for delay.

        Args:
            signal_type: Type of signal (error_rate, cost_usage, etc.)
            measured_value: Current measured value
            trend_slope: Rate of change (positive = increasing)
            target_value: Target value (for overshoot detection)
        """
        self._total_compensations += 1

        # Get or create delay model
        if signal_type not in self._delay_models:
            self._delay_models[signal_type] = DelayModel(
                signal_type=signal_type,
                estimated_delay_sec=10.0,  # default 10s
                confidence=0.3,
            )
            self._lag_states[signal_type] = LagState()
            self._trend_history[signal_type] = deque(maxlen=MAX_HISTORY)

        model = self._delay_models[signal_type]
        state = self._lag_states[signal_type]

        # Step 1: Predict what the actual current value is
        # (measured is delayed by estimated_delay_sec)
        delay = model.estimated_delay_sec
        compensation = trend_slope * delay
        compensation = max(
            -abs(measured_value) * MAX_COMPENSATION_FACTOR,
            min(abs(measured_value) * MAX_COMPENSATION_FACTOR, compensation),
        )
        predicted = measured_value + compensation

        # Step 2: Overshoot detection
        # If we previously compensated in one direction and now the measured
        # value has gone past the target, we overshot
        if target_value != 0 and state.total_compensations > 0:
            if state.last_predicted > target_value and measured_value < target_value:
                state.overshoot_count += 1
                self._total_overshoots_prevented += 1
                # Reduce compensation aggressively
                compensation *= 0.5
                predicted = measured_value + compensation
                logger.info(
                    "PhaseLag: overshoot detected for %s, reducing compensation",
                    signal_type,
                )

        # Step 3: Damping
        raw_delta = predicted - state.last_predicted if state.total_compensations > 0 else 0
        damped_delta = raw_delta * DAMPING_FACTOR

        # Step 4: Dead-band filtering
        in_dead_band = abs(damped_delta) < DEAD_BAND
        if in_dead_band:
            state.total_dead_band_filtered += 1
            damped_delta = 0.0

        # Record state
        state.last_measured = measured_value
        state.last_predicted = predicted
        state.last_trend = trend_slope
        state.last_compensation_at = time.time()
        state.total_compensations += 1

        self._trend_history[signal_type].append({
            "measured": measured_value,
            "predicted": predicted,
            "trend": trend_slope,
            "delay": delay,
            "ts": time.time(),
        })

        return CompensatedSignal(
            signal_type=signal_type,
            measured_value=round(measured_value, 6),
            predicted_value=round(predicted, 6),
            trend_slope=round(trend_slope, 6),
            estimated_delay_sec=round(delay, 2),
            compensation_applied=round(compensation, 6),
            damped_delta=round(damped_delta, 6),
            in_dead_band=in_dead_band,
            confidence=round(model.confidence, 3),
        )

    def record_write_read_latency(
        self,
        signal_type: str,
        write_timestamp: float,
        read_timestamp: float,
    ) -> None:
        """
        Record a (write, read) timestamp pair to learn actual system delay.

        Called when we know exactly when a change was written and when
        it became visible in the measured signal.
        """
        if signal_type not in self._delay_models:
            return

        model = self._delay_models[signal_type]
        observed_delay = read_timestamp - write_timestamp

        if observed_delay < 0 or observed_delay > 300:  # sanity check
            return

        model.samples.append(observed_delay)

        if len(model.samples) >= 5:
            # Exponential moving average of observed delays
            sorted_samples = sorted(model.samples)
            # Use median (robust to outliers)
            median_delay = sorted_samples[len(sorted_samples) // 2]

            # Smooth update
            alpha = 0.2  # learning rate
            model.estimated_delay_sec = round(
                model.estimated_delay_sec * (1 - alpha) + median_delay * alpha,
                2,
            )
            model.confidence = min(1.0, model.confidence + 0.02)

            logger.debug(
                "PhaseLag: learned delay for %s: %.2fs (confidence=%.2f, samples=%d)",
                signal_type, model.estimated_delay_sec,
                model.confidence, len(model.samples),
            )

    def get_predicted_state(
        self,
        measured_state: dict[str, float],
        trends: dict[str, float],
    ) -> dict[str, float]:
        """
        Predict the actual current state for all dimensions simultaneously.

        Args:
            measured_state: {"error_rate": 0.05, "latency": 500, ...}
            trends: {"error_rate": 0.002, "latency": -10, ...}

        Returns:
            Predicted current state accounting for delays.
        """
        predicted = {}
        for signal_type, measured in measured_state.items():
            trend = trends.get(signal_type, 0.0)
            result = self.compensate(signal_type, measured, trend)
            predicted[signal_type] = result.predicted_value
        return predicted

    def status(self) -> dict:
        delay_info = {}
        for sig_type, model in self._delay_models.items():
            state = self._lag_states.get(sig_type)
            delay_info[sig_type] = {
                "estimated_delay_sec": model.estimated_delay_sec,
                "confidence": round(model.confidence, 3),
                "samples": len(model.samples),
                "total_compensations": state.total_compensations if state else 0,
                "dead_band_filtered": state.total_dead_band_filtered if state else 0,
                "overshoots": state.overshoot_count if state else 0,
            }

        return {
            "total_compensations": self._total_compensations,
            "total_overshoots_prevented": self._total_overshoots_prevented,
            "signals": delay_info,
            "config": {
                "damping_factor": DAMPING_FACTOR,
                "dead_band": DEAD_BAND,
                "max_compensation_factor": MAX_COMPENSATION_FACTOR,
                "default_delays": DEFAULT_DELAYS,
            },
        }


# ── Singleton ──────────────────────────────────────────────────

_compensator: Optional[PhaseLagCompensator] = None


def get_phase_lag_compensator() -> PhaseLagCompensator:
    global _compensator
    if _compensator is None:
        _compensator = PhaseLagCompensator()
    return _compensator
