"""
services/coordination/runtime_state_machine.py
───────────────────────────────────────────────
Global Runtime State Machine (FSM)

Formalizes the 5-state lifecycle of the AI orchestration runtime.
All other subsystems (routing engine, traffic shaping, retry budget) query
this machine to adapt their behavior deterministically.

States:
  NORMAL       — all providers healthy, standard routing
  DEGRADED     — ≥1 provider unhealthy, routing adapts but continues normally
  PRESSURED    — error rate >15% or concurrency >75%, free-tier throttled
  EMERGENCY    — all primary providers frozen OR margin collapse, cheap-only
  RECOVERY     — providers recovering, gradual re-enablement (2-min cooldown)

Transitions:
  NORMAL      → DEGRADED   (degraded_provider_count ≥ 1)
  DEGRADED    → NORMAL     (degraded_provider_count = 0)
  DEGRADED    → PRESSURED  (error_rate > 0.15 or concurrency > 0.75)
  PRESSURED   → EMERGENCY  (primary_frozen_all or margin < 0)
  PRESSURED   → DEGRADED   (error_rate < 0.10 and concurrency < 0.60)
  EMERGENCY   → RECOVERY   (any primary unfreezes)
  RECOVERY    → NORMAL     (cooldown_elapsed and all_primaries_healthy)

State is stored in Redis (with in-memory fallback) and broadcast via a
published key so all runtime instances converge.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from enum import Enum
from typing import Dict, Optional

logger = logging.getLogger(__name__)

# ── Redis keys ─────────────────────────────────────────────────────────────────

_KEY_STATE          = "runtime_state_machine:state"
_KEY_ENTERED_AT     = "runtime_state_machine:entered_at"
_KEY_DEGRADED_COUNT = "runtime_state_machine:degraded_count"

RECOVERY_COOLDOWN_SECONDS = 120   # must stay in RECOVERY for this long before → NORMAL
PRIMARY_PROVIDERS          = {"openai", "anthropic", "gemini"}


# ── State enumeration ─────────────────────────────────────────────────────────

class RuntimeState(str, Enum):
    NORMAL    = "NORMAL"
    DEGRADED  = "DEGRADED"
    PRESSURED = "PRESSURED"
    EMERGENCY = "EMERGENCY"
    RECOVERY  = "RECOVERY"


# ── Per-state routing behaviour matrix ──────────────────────────────────────

STATE_BEHAVIOUR: Dict[RuntimeState, dict] = {
    RuntimeState.NORMAL: {
        "max_tier":              "high",
        "free_throttle":         False,
        "retry_budget_factor":   1.0,      # full budget
        "traffic_shape_factor":  1.0,      # no throttling
        "description": "All systems nominal — full routing capability active",
    },
    RuntimeState.DEGRADED: {
        "max_tier":              "high",   # still allowed, weighter penalizes degraded
        "free_throttle":         False,
        "retry_budget_factor":   0.75,
        "traffic_shape_factor":  0.90,
        "description": "≥1 provider degraded — routing adapted, continuity maintained",
    },
    RuntimeState.PRESSURED: {
        "max_tier":              "mid",
        "free_throttle":         True,     # free-tier users get 429 at lower threshold
        "retry_budget_factor":   0.50,
        "traffic_shape_factor":  0.60,
        "description": "High error-rate or concurrency — free-tier throttled, max tier = mid",
    },
    RuntimeState.EMERGENCY: {
        "max_tier":              "cheap",
        "free_throttle":         True,
        "retry_budget_factor":   0.25,
        "traffic_shape_factor":  0.30,
        "description": "Critical failure — all traffic forced to cheapest tier, free-tier heavily throttled",
    },
    RuntimeState.RECOVERY: {
        "max_tier":              "mid",    # cautiously allow mid during recovery
        "free_throttle":         False,
        "retry_budget_factor":   0.60,
        "traffic_shape_factor":  0.75,
        "description": "Recovering from emergency — mid-tier re-enabled, monitoring closely",
    },
}


class RuntimeStateMachine:
    """
    Thread-safe, Redis-backed runtime FSM.
    Transitions are evaluated on each `evaluate()` call.
    Queried by routing / traffic shaping via `get_behaviour()`.
    """

    def __init__(self, redis_client=None) -> None:
        self._redis = redis_client
        self._lock  = threading.Lock()
        self._state: RuntimeState      = RuntimeState.NORMAL
        self._entered_at: float        = time.monotonic()
        self._degraded_count: int      = 0

    # ── Redis helpers ─────────────────────────────────────────────────────────

    def _get_client(self):
        if self._redis:
            return self._redis
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            w = get_redis_wrapper()
            if w and w.health.is_available:
                return w.get_raw_client()
        except Exception:
            pass
        return None

    # ── State accessors ───────────────────────────────────────────────────────

    def current_state(self) -> RuntimeState:
        """Return the current state (in-memory, fast)."""
        with self._lock:
            return self._state

    def get_behaviour(self) -> dict:
        """Return the behaviour matrix for the current state."""
        return STATE_BEHAVIOUR[self.current_state()]

    # ── State mutation ────────────────────────────────────────────────────────

    def _transition_to(self, new_state: RuntimeState, reason: str = "") -> None:
        with self._lock:
            old = self._state
            if old == new_state:
                return
            self._state      = new_state
            self._entered_at = time.monotonic()
        logger.warning(
            "runtime_state_machine.transition %s → %s reason=%s",
            old.value, new_state.value, reason,
        )

    # ── Evaluation (call periodically or on provider-health events) ───────────

    async def evaluate(
        self,
        *,
        degraded_provider_count: int = 0,
        error_rate:              float = 0.0,
        concurrency_pct:         float = 0.0,
        primary_providers_frozen: int   = 0,
        global_margin:           float  = 0.5,
    ) -> RuntimeState:
        """
        Evaluate current conditions and transition if thresholds are met.
        Call from a background task (e.g. every 15 s via health probe).

        Returns the (possibly new) state.
        """
        with self._lock:
            current = self._state
            elapsed = time.monotonic() - self._entered_at

        # ── Transitions ───────────────────────────────────────────────────────

        if current == RuntimeState.NORMAL:
            if degraded_provider_count >= 1:
                self._transition_to(RuntimeState.DEGRADED, f"degraded_count={degraded_provider_count}")

        elif current == RuntimeState.DEGRADED:
            if degraded_provider_count == 0:
                self._transition_to(RuntimeState.NORMAL, "all providers healthy")
            elif error_rate > 0.15 or concurrency_pct > 0.75:
                self._transition_to(
                    RuntimeState.PRESSURED,
                    f"error_rate={error_rate:.2%} concurrency={concurrency_pct:.1%}",
                )

        elif current == RuntimeState.PRESSURED:
            if primary_providers_frozen >= len(PRIMARY_PROVIDERS) or global_margin < 0:
                self._transition_to(
                    RuntimeState.EMERGENCY,
                    f"frozen_primaries={primary_providers_frozen} margin={global_margin:.2f}",
                )
            elif error_rate < 0.10 and concurrency_pct < 0.60:
                self._transition_to(
                    RuntimeState.DEGRADED,
                    f"pressure relieved error_rate={error_rate:.2%}",
                )

        elif current == RuntimeState.EMERGENCY:
            if primary_providers_frozen < len(PRIMARY_PROVIDERS):
                self._transition_to(
                    RuntimeState.RECOVERY,
                    f"primary unfreezing frozen_count={primary_providers_frozen}",
                )

        elif current == RuntimeState.RECOVERY:
            if elapsed >= RECOVERY_COOLDOWN_SECONDS and degraded_provider_count == 0:
                self._transition_to(RuntimeState.NORMAL, f"recovery cooldown elapsed={elapsed:.0f}s")
            elif error_rate > 0.15 or concurrency_pct > 0.75:
                # Re-escalate if conditions worsen during recovery
                self._transition_to(
                    RuntimeState.PRESSURED,
                    f"re-escalating from recovery: error_rate={error_rate:.2%}",
                )

        # ── Persist to Redis (best-effort) ────────────────────────────────────
        try:
            r = self._get_client()
            if r:
                await r.set(_KEY_STATE, self._state.value)
                await r.set(_KEY_ENTERED_AT, str(self._entered_at))
        except Exception:
            pass

        return self.current_state()

    # ── Snapshot ──────────────────────────────────────────────────────────────

    def snapshot(self) -> dict:
        with self._lock:
            state    = self._state
            elapsed  = time.monotonic() - self._entered_at
        behaviour = STATE_BEHAVIOUR[state]
        return {
            "state":              state.value,
            "state_description":  behaviour["description"],
            "seconds_in_state":   round(elapsed, 1),
            "max_tier":           behaviour["max_tier"],
            "free_throttle":      behaviour["free_throttle"],
            "retry_budget_factor": behaviour["retry_budget_factor"],
            "traffic_shape_factor": behaviour["traffic_shape_factor"],
        }

    # ── Manual override (admin API) ────────────────────────────────────────────

    async def force_state(self, state: RuntimeState, reason: str = "admin") -> None:
        """Force-transition to a specific state (admin use only)."""
        self._transition_to(state, f"FORCED:{reason}")
        try:
            r = self._get_client()
            if r:
                await r.set(_KEY_STATE, state.value)
        except Exception:
            pass


# ── Singleton ─────────────────────────────────────────────────────────────────

_state_machine: Optional[RuntimeStateMachine] = None
_sm_lock = threading.Lock()


def get_state_machine() -> RuntimeStateMachine:
    global _state_machine
    if _state_machine is None:
        with _sm_lock:
            if _state_machine is None:
                _state_machine = RuntimeStateMachine()
    return _state_machine
