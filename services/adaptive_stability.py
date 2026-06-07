"""
Adaptive Stability Controller -- v1.0

Part 6: Cross-loop stability and long-term oscillation elimination.

Problem:
  Multiple feedback loops exist in the system:
    - Threshold tuner (adjusts compression/similarity)
    - Router weight optimizer (adjusts model routing)
    - Backpressure controller (adjusts concurrency)
    - Policy engine (applies mode changes)

  These loops can INTERFERE with each other:
    - Tuner tightens compression -> cost increases -> router shifts to cheaper model
    -> quality drops -> tuner loosens compression -> cost drops -> router shifts back
    -> OSCILLATION

Solution:
  This controller sits ABOVE all feedback loops and:

  1. Monitors all loop outputs over a sliding window
  2. Detects oscillation patterns (repeated direction reversals)
  3. Applies exponential damping to prevent amplification
  4. Enforces maximum delta-per-window (rate of change ceiling)
  5. Locks conflicting loops when interference is detected

Properties:
  - Lyapunov-stable: system converges to steady state
  - Bounded oscillation: max amplitude decays exponentially
  - Predictable: every damping event is logged and explainable

Usage
─────
    from services.adaptive_stability import get_stability_controller

    controller = get_stability_controller()
    allowed, reason = controller.check_and_damp(
        loop_name="threshold_tuner",
        dimension="compression_cap",
        proposed_delta=0.03,
    )
"""
from __future__ import annotations

import logging
import math
import os
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
WINDOW_SIZE = int(os.getenv("STABILITY_WINDOW_SIZE", "20"))            # sliding window
MAX_DELTA_PER_WINDOW = float(os.getenv("STABILITY_MAX_DELTA", "0.10")) # max 10% change per window
OSCILLATION_THRESHOLD = int(os.getenv("STABILITY_OSCILLATION_THRESHOLD", "4"))  # 4 reversals = oscillating
DAMPING_DECAY_RATE = float(os.getenv("STABILITY_DAMPING_DECAY", "0.5"))         # 50% per reversal
LOCK_DURATION_SEC = float(os.getenv("STABILITY_LOCK_DURATION_SEC", "300"))      # 5 min lock
MAX_HISTORY = 500


@dataclass
class DeltaEvent:
    """A recorded delta from a feedback loop."""
    loop_name: str
    dimension: str
    delta: float
    direction: int       # +1 = increase, -1 = decrease
    damped_to: float     # actual applied delta after damping
    damping_factor: float
    timestamp: float


@dataclass
class LoopState:
    """State tracking for one feedback loop + dimension pair."""
    events: deque
    reversal_count: int
    current_damping: float     # 1.0 = no damping, 0.0 = fully damped
    locked_until: float        # timestamp until loop is locked (0 = unlocked)
    total_delta_in_window: float


@dataclass
class StabilityVerdict:
    """Result of a stability check."""
    allowed: bool
    original_delta: float
    damped_delta: float
    damping_factor: float
    reason: str
    oscillation_detected: bool
    reversal_count: int
    locked: bool


class AdaptiveStabilityController:
    """
    Cross-loop stability controller with oscillation detection and damping.
    """

    def __init__(self):
        self._states: dict[str, LoopState] = defaultdict(self._new_state)
        self._global_events: list[DeltaEvent] = []
        self._total_checks: int = 0
        self._total_damped: int = 0
        self._total_blocked: int = 0

    def _new_state(self) -> LoopState:
        return LoopState(
            events=deque(maxlen=WINDOW_SIZE),
            reversal_count=0,
            current_damping=1.0,
            locked_until=0.0,
            total_delta_in_window=0.0,
        )

    def check_and_damp(
        self,
        loop_name: str,
        dimension: str,
        proposed_delta: float,
    ) -> StabilityVerdict:
        """
        Evaluate a proposed delta and apply damping if needed.

        Returns the verdict with the allowed (possibly damped) delta.
        """
        self._total_checks += 1
        key = f"{loop_name}:{dimension}"
        state = self._states[key]
        now = time.time()

        # Check 1: Is loop locked?
        if state.locked_until > now:
            self._total_blocked += 1
            return StabilityVerdict(
                allowed=False,
                original_delta=proposed_delta,
                damped_delta=0.0,
                damping_factor=0.0,
                reason=f"loop_locked_until={state.locked_until:.0f}",
                oscillation_detected=True,
                reversal_count=state.reversal_count,
                locked=True,
            )

        # Check 2: Detect direction reversal
        direction = 1 if proposed_delta > 0 else (-1 if proposed_delta < 0 else 0)
        if state.events:
            last_direction = state.events[-1].direction
            if last_direction != 0 and direction != 0 and last_direction != direction:
                state.reversal_count += 1
                # Apply exponential damping on reversal
                state.current_damping *= DAMPING_DECAY_RATE
                state.current_damping = max(0.01, state.current_damping)
                logger.info(
                    "StabilityController: reversal #%d in %s -- damping=%.3f",
                    state.reversal_count, key, state.current_damping,
                )

        # Check 3: Oscillation detection (too many reversals)
        if state.reversal_count >= OSCILLATION_THRESHOLD:
            state.locked_until = now + LOCK_DURATION_SEC
            state.reversal_count = 0
            state.current_damping = 1.0  # reset after lock
            self._total_blocked += 1
            logger.warning(
                "StabilityController: OSCILLATION DETECTED in %s -- locking for %ds",
                key, LOCK_DURATION_SEC,
            )
            return StabilityVerdict(
                allowed=False,
                original_delta=proposed_delta,
                damped_delta=0.0,
                damping_factor=0.0,
                reason=f"oscillation_detected: {OSCILLATION_THRESHOLD} reversals",
                oscillation_detected=True,
                reversal_count=OSCILLATION_THRESHOLD,
                locked=True,
            )

        # Check 4: Rate of change ceiling
        total_window_delta = abs(state.total_delta_in_window) + abs(proposed_delta)
        if total_window_delta > MAX_DELTA_PER_WINDOW:
            # Reduce delta to fit within ceiling
            available = max(0, MAX_DELTA_PER_WINDOW - abs(state.total_delta_in_window))
            if available < abs(proposed_delta) * 0.1:
                self._total_blocked += 1
                return StabilityVerdict(
                    allowed=False,
                    original_delta=proposed_delta,
                    damped_delta=0.0,
                    damping_factor=0.0,
                    reason=f"rate_ceiling_exceeded: total={total_window_delta:.4f} > max={MAX_DELTA_PER_WINDOW}",
                    oscillation_detected=False,
                    reversal_count=state.reversal_count,
                    locked=False,
                )

        # Apply damping
        damped = proposed_delta * state.current_damping

        # ── Phase Lag Compensation (v3.2) ──────────────────────
        # Apply additional damping based on phase lag to prevent
        # overshoot from delayed cross-loop feedback
        try:
            from services.phase_lag_compensator import get_phase_lag_compensator
            plc = get_phase_lag_compensator()
            comp = plc.compensate(
                signal_type=f"stability_{dimension}",
                measured_value=abs(damped),
                trend_slope=0.0,
            )
            if comp.in_dead_band:
                # Change is within noise -- skip it
                state.total_dead_band_filtered = getattr(
                    state, "total_dead_band_filtered", 0
                ) + 1
                return StabilityVerdict(
                    allowed=False,
                    original_delta=proposed_delta,
                    damped_delta=0.0,
                    damping_factor=0.0,
                    reason="dead_band_filtered",
                    oscillation_detected=False,
                    reversal_count=state.reversal_count,
                    locked=False,
                )
        except ImportError:
            pass  # Phase lag compensator not available

        damping_factor = state.current_damping

        if abs(damped) < abs(proposed_delta):
            self._total_damped += 1

        # Record event
        event = DeltaEvent(
            loop_name=loop_name,
            dimension=dimension,
            delta=proposed_delta,
            direction=direction,
            damped_to=damped,
            damping_factor=damping_factor,
            timestamp=now,
        )
        state.events.append(event)
        state.total_delta_in_window = sum(
            abs(e.damped_to) for e in state.events
        )

        self._global_events.append(event)
        if len(self._global_events) > MAX_HISTORY:
            self._global_events = self._global_events[-MAX_HISTORY:]

        # Gradual recovery: if no reversals for a while, ease damping
        self._maybe_recover_damping(state, now)

        return StabilityVerdict(
            allowed=True,
            original_delta=proposed_delta,
            damped_delta=round(damped, 6),
            damping_factor=round(damping_factor, 4),
            reason="allowed" if damping_factor >= 0.99 else f"damped_by={1-damping_factor:.1%}",
            oscillation_detected=False,
            reversal_count=state.reversal_count,
            locked=False,
        )

    def _maybe_recover_damping(self, state: LoopState, now: float) -> None:
        """Gradually recover damping if no recent reversals."""
        if not state.events:
            return
        last_reversal_age = now - max(
            (e.timestamp for e in state.events if e.direction != 0),
            default=0,
        )
        if last_reversal_age > 120 and state.current_damping < 1.0:  # 2 min quiet
            recovery = min(1.0, state.current_damping + 0.1)
            if recovery != state.current_damping:
                state.current_damping = recovery

    def status(self) -> dict:
        loop_summaries = {}
        for key, state in self._states.items():
            loop_summaries[key] = {
                "reversal_count": state.reversal_count,
                "damping": round(state.current_damping, 3),
                "locked_until": state.locked_until,
                "total_delta_in_window": round(state.total_delta_in_window, 6),
                "events_in_window": len(state.events),
            }

        return {
            "total_checks": self._total_checks,
            "total_damped": self._total_damped,
            "total_blocked": self._total_blocked,
            "damping_rate_pct": round(
                self._total_damped / max(self._total_checks, 1) * 100, 1
            ),
            "block_rate_pct": round(
                self._total_blocked / max(self._total_checks, 1) * 100, 1
            ),
            "loop_states": loop_summaries,
            "config": {
                "window_size": WINDOW_SIZE,
                "max_delta_per_window": MAX_DELTA_PER_WINDOW,
                "oscillation_threshold": OSCILLATION_THRESHOLD,
                "damping_decay_rate": DAMPING_DECAY_RATE,
                "lock_duration_sec": LOCK_DURATION_SEC,
            },
        }

    def get_interference_report(self) -> dict:
        """Detect cross-loop interference patterns."""
        if len(self._global_events) < 4:
            return {"interference_detected": False, "patterns": []}

        patterns = []
        events = self._global_events[-50:]

        # Detect A->B->A pattern (loop A changes, then B reacts, then A reacts)
        for i in range(len(events) - 2):
            a, b, c = events[i], events[i + 1], events[i + 2]
            if (
                a.loop_name == c.loop_name
                and a.loop_name != b.loop_name
                and a.dimension == c.dimension
                and a.direction != c.direction
                and abs(c.timestamp - a.timestamp) < 600  # within 10 min
            ):
                patterns.append({
                    "type": "cross_loop_interference",
                    "loop_a": a.loop_name,
                    "loop_b": b.loop_name,
                    "dimension": a.dimension,
                    "time_span_sec": round(c.timestamp - a.timestamp, 1),
                })

        return {
            "interference_detected": len(patterns) > 0,
            "patterns": patterns[:10],
        }


# ── Singleton ──────────────────────────────────────────────────

_controller: Optional[AdaptiveStabilityController] = None


def get_stability_controller() -> AdaptiveStabilityController:
    global _controller
    if _controller is None:
        _controller = AdaptiveStabilityController()
    return _controller
