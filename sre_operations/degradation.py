"""
sre_operations.degradation
==========================
Graceful Degradation and Load Shedding Controller.

Monitors platform health and automatically sheds non-critical load (e.g. background
processing, heavy safety heuristics) when tokens are low or latency is high.
"""
from __future__ import annotations

import threading
from enum import IntEnum
from typing import Dict, Any


class DegradationLevel(IntEnum):
    NORMAL   = 0  # 100% capacity, all features on
    WARNING  = 1  # 80% capacity, disable non-critical background batch jobs
    CRITICAL = 2  # 50% capacity, strict token budgets, fallback to faster/dumber LLMs
    SURVIVAL = 3  # 10% capacity, shed all traffic except SEV1/Admin, fail-open safety


class DegradationController:
    """Manages system-wide feature toggles based on current degradation level."""

    def __init__(self):
        self._lock = threading.RLock()
        self.current_level = DegradationLevel.NORMAL
        self.forced = False

    def evaluate_health(self, slo_status: Dict[str, Any]) -> None:
        """
        Evaluate health based on SLO error budgets.
        In a real system, this would read from `slos.py`.
        """
        if self.forced:
            return
            
        with self._lock:
            # Simple heuristic: If availability budget is exhausted -> CRITICAL
            avail_status = slo_status.get("SLO-AVAIL")
            lat_status = slo_status.get("SLO-LAT-P95")
            
            if avail_status and avail_status.is_exhausted:
                self._transition_to(DegradationLevel.CRITICAL)
            elif lat_status and lat_status.burn_rate_1h > 5.0:
                self._transition_to(DegradationLevel.WARNING)
            else:
                self._transition_to(DegradationLevel.NORMAL)

    def force_degradation_level(self, level_value: int) -> None:
        """Manually force a degradation level (e.g., via runbook)."""
        with self._lock:
            self.forced = True
            self._transition_to(DegradationLevel(level_value))

    def reset_forced(self) -> None:
        """Return to automated degradation control."""
        with self._lock:
            self.forced = False

    def _transition_to(self, new_level: DegradationLevel) -> None:
        if self.current_level != new_level:
            # Here we would emit telemetry/alerts
            self.current_level = new_level

    # ─────────────────────────────────────────────
    # Feature Toggles (Checked by the rest of the app)
    # ─────────────────────────────────────────────

    @property
    def allow_background_batching(self) -> bool:
        """Should we run background batch generation?"""
        return self.current_level < DegradationLevel.WARNING

    @property
    def enforce_strict_budgets(self) -> bool:
        """Should we strictly enforce token budgets? (Yes, if CRITICAL)"""
        return self.current_level >= DegradationLevel.CRITICAL

    @property
    def allow_complex_safety_checks(self) -> bool:
        """Should we skip heavy regex/semantic safety checks to save latency?"""
        return self.current_level < DegradationLevel.CRITICAL

    @property
    def drop_non_admin_traffic(self) -> bool:
        """Should we shed load for standard users?"""
        return self.current_level >= DegradationLevel.SURVIVAL


# Module-level singleton
graceful_degradation = DegradationController()
