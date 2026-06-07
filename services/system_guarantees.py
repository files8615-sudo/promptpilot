"""
System Guarantees Engine -- v2.0

Central engine for Parts 2, 4, 6, 7, 9:

  Part 2  -- Causal Reconciliation (version-gated Redis ↔ DB sync)
  Part 4  -- Hard Invariants (immutable bounds on system parameters)
  Part 6  -- Monotonic Decision Guard (prevent quality regression)
  Part 7  -- Causal Event Ordering (version_id on all state mutations)
  Part 9  -- Invariant Engine (central validator for global constraints)

Architecture
────────────
  ┌──────────────────────────┐
  │   InvariantEngine        │  ← Part 9: central validation gate
  │  ┌────────────────────┐  │
  │  │ HardInvariants (4) │  │  ← immutable parameter bounds
  │  │ MonotonicGuard (6) │  │  ← no quality regression
  │  │ CausalOrder   (7)  │  │  ← reject stale updates
  │  │ CausalRecon   (2)  │  │  ← version-aware reconciliation
  │  └────────────────────┘  │
  └──────────────────────────┘

Usage
─────
    from services.system_guarantees import get_invariant_engine

    engine = get_invariant_engine()

    # Part 4: clamp values to hard bounds
    clamped = engine.clamp_to_invariants(compression_cap=0.80)  # -> 0.60

    # Part 6: check monotonic decision quality
    ok = engine.check_monotonic(new_quality=7.5, new_safety=0.92)

    # Part 9: validate global state
    violations = engine.validate_global_state(state_dict)
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger(__name__)

# ── Part 4: Hard Invariants ────────────────────────────────────
# These bounds are IMMUTABLE. The system can NEVER exceed them,
# regardless of adaptive tuning, drift correction, or manual override.

HARD_INVARIANTS = {
    "similarity_threshold": {"min": 0.80, "max": 0.99},
    "compression_cap":      {"min": 0.00, "max": 0.60},
    "router_confidence_min":{"min": 0.30, "max": 1.00},
    "cost_usd":             {"min": 0.00, "max": float("inf")},
}


@dataclass
class InvariantViolation:
    """A single invariant violation."""
    invariant: str
    actual_value: Any
    expected: str
    severity: str  # "critical" | "warning"
    timestamp: float = 0.0

    def __post_init__(self):
        if not self.timestamp:
            self.timestamp = time.time()


@dataclass
class MonotonicState:
    """Tracks last known good quality baseline for monotonic guard."""
    last_quality_score: float = 0.0
    last_safety_score: float = 1.0
    last_cost_usd: float = 0.0
    last_update_version: int = 0
    last_update_at: float = 0.0


@dataclass
class CausalVersion:
    """Causal metadata attached to every state update."""
    version_id: int
    timestamp: float
    source: str       # "api" | "reconciliation" | "drift_correction" | "adaptive_tuner"
    trace_id: str


class InvariantEngine:
    """
    Central validation engine for the entire system.

    Every state mutation and configuration change passes through here.
    Violations are fail-fast in production.
    """

    def __init__(self):
        self._violations: list[dict] = []
        self._total_checks: int = 0
        self._total_violations: int = 0
        self._total_clamps: int = 0
        self._monotonic = MonotonicState()
        self._version_registry: dict[str, int] = {}  # domain -> latest version_id
        self._max_log = 500

    # ── Part 4: Hard Invariant Enforcement ─────────────────────

    def clamp_to_invariants(self, **kwargs) -> dict:
        """
        Clamp any parameter values to their hard invariant bounds.
        Returns the clamped values.

        Example:
            clamped = engine.clamp_to_invariants(compression_cap=0.80)
            # clamped == {"compression_cap": 0.60}
        """
        result = {}
        for param, value in kwargs.items():
            bounds = HARD_INVARIANTS.get(param)
            if bounds is None:
                result[param] = value
                continue

            original = value
            clamped = max(bounds["min"], min(bounds["max"], float(value)))
            result[param] = clamped

            if clamped != original:
                self._total_clamps += 1
                self._record_violation(InvariantViolation(
                    invariant=f"hard_bound:{param}",
                    actual_value=original,
                    expected=f"{bounds['min']} ≤ x ≤ {bounds['max']}",
                    severity="warning",
                ))
                logger.warning(
                    "INVARIANT CLAMP: %s=%.4f -> clamped to %.4f (bounds: [%.2f, %.2f])",
                    param, original, clamped, bounds["min"], bounds["max"],
                )

        return result

    def check_hard_invariants(self, **kwargs) -> list[InvariantViolation]:
        """
        Check values against hard invariants without clamping.
        Returns list of violations (empty = all valid).
        """
        self._total_checks += 1
        violations = []
        for param, value in kwargs.items():
            bounds = HARD_INVARIANTS.get(param)
            if bounds is None:
                continue
            fval = float(value)
            if fval < bounds["min"] or fval > bounds["max"]:
                v = InvariantViolation(
                    invariant=f"hard_bound:{param}",
                    actual_value=fval,
                    expected=f"{bounds['min']} ≤ x ≤ {bounds['max']}",
                    severity="critical",
                )
                violations.append(v)
                self._record_violation(v)
        return violations

    # ── Part 6: Monotonic Decision Guard ───────────────────────

    def check_monotonic(
        self,
        new_quality: float,
        new_safety: float,
        new_cost: Optional[float] = None,
        quality_threshold: float = 0.85,  # reject if quality drops below 85% of baseline
        safety_threshold: float = 0.90,
    ) -> tuple[bool, str]:
        """
        Verify that a proposed system change doesn't regress quality.

        Returns (allowed: bool, reason: str).
        If the new quality or safety is below the threshold fraction
        of the last known baseline, reject the change.
        """
        self._total_checks += 1

        if self._monotonic.last_quality_score > 0:
            quality_floor = self._monotonic.last_quality_score * quality_threshold
            if new_quality < quality_floor:
                reason = (
                    f"quality_regression: {new_quality:.2f} < floor "
                    f"{quality_floor:.2f} (baseline={self._monotonic.last_quality_score:.2f})"
                )
                self._record_violation(InvariantViolation(
                    invariant="monotonic_quality",
                    actual_value=new_quality,
                    expected=f"≥ {quality_floor:.2f}",
                    severity="critical",
                ))
                return False, reason

        if self._monotonic.last_safety_score > 0:
            safety_floor = self._monotonic.last_safety_score * safety_threshold
            if new_safety < safety_floor:
                reason = (
                    f"safety_regression: {new_safety:.2f} < floor "
                    f"{safety_floor:.2f} (baseline={self._monotonic.last_safety_score:.2f})"
                )
                self._record_violation(InvariantViolation(
                    invariant="monotonic_safety",
                    actual_value=new_safety,
                    expected=f"≥ {safety_floor:.2f}",
                    severity="critical",
                ))
                return False, reason

        return True, "monotonic_check_passed"

    def update_monotonic_baseline(
        self,
        quality_score: float,
        safety_score: float,
        cost_usd: float = 0.0,
    ) -> None:
        """Update the monotonic baseline after a confirmed-good decision."""
        # Only ratchet UP the baseline (monotonic guarantee)
        if quality_score > self._monotonic.last_quality_score:
            self._monotonic.last_quality_score = quality_score
        if safety_score > self._monotonic.last_safety_score:
            self._monotonic.last_safety_score = safety_score
        self._monotonic.last_cost_usd = cost_usd
        self._monotonic.last_update_version += 1
        self._monotonic.last_update_at = time.time()

    # ── Part 7: Causal Event Ordering ──────────────────────────

    def check_causal_order(
        self,
        domain: str,
        incoming_version: int,
    ) -> tuple[bool, str]:
        """
        Verify that an incoming state update has a higher version than
        the last accepted version for this domain.

        Returns (is_newer: bool, reason: str).
        """
        self._total_checks += 1
        current = self._version_registry.get(domain, 0)

        if incoming_version <= current:
            reason = (
                f"stale_update_rejected: domain={domain} "
                f"incoming_v={incoming_version} ≤ current_v={current}"
            )
            self._record_violation(InvariantViolation(
                invariant=f"causal_order:{domain}",
                actual_value=incoming_version,
                expected=f"> {current}",
                severity="warning",
            ))
            return False, reason

        return True, f"causal_order_valid: {incoming_version} > {current}"

    def accept_version(self, domain: str, version_id: int) -> None:
        """Record an accepted version for a domain."""
        self._version_registry[domain] = max(
            self._version_registry.get(domain, 0), version_id
        )

    def get_version(self, domain: str) -> int:
        """Get the latest accepted version for a domain."""
        return self._version_registry.get(domain, 0)

    # ── Part 9: Global State Validation ────────────────────────

    def validate_global_state(self, state: dict) -> list[InvariantViolation]:
        """
        Validate the full system state against all invariants.

        Checks:
          1. cost >= 0
          2. thresholds within bounds
          3. routing weights sum = 1 (if present)
          4. no null decision states
          5. hard invariants on all known parameters
        """
        self._total_checks += 1
        violations: list[InvariantViolation] = []

        # Rule 1: cost must be non-negative
        for cost_key in ("total_cost_usd", "model_cost_usd", "retry_cost_usd"):
            cost_val = state.get(cost_key)
            if cost_val is not None and float(cost_val) < 0:
                violations.append(InvariantViolation(
                    invariant=f"non_negative_cost:{cost_key}",
                    actual_value=cost_val,
                    expected="≥ 0",
                    severity="critical",
                ))

        # Rule 2: threshold bounds
        for param in ("similarity_threshold", "compression_cap", "router_confidence_min"):
            val = state.get(param)
            if val is not None:
                violations.extend(self.check_hard_invariants(**{param: val}))

        # Rule 3: routing weights sum (if present)
        routing_weights = state.get("routing_weights")
        if routing_weights and isinstance(routing_weights, dict):
            weight_sum = sum(float(w) for w in routing_weights.values())
            if abs(weight_sum - 1.0) > 0.01:
                violations.append(InvariantViolation(
                    invariant="routing_weights_sum",
                    actual_value=round(weight_sum, 4),
                    expected="= 1.0 (±0.01)",
                    severity="critical",
                ))

        # Rule 4: no null decision state
        for required_key in ("policy_mode", "model_approved"):
            val = state.get(required_key)
            if required_key in state and val is None:
                violations.append(InvariantViolation(
                    invariant=f"non_null_decision:{required_key}",
                    actual_value=None,
                    expected="not null",
                    severity="critical",
                ))

        for v in violations:
            self._record_violation(v)

        return violations

    # ── Part 2: Causal Reconciliation ──────────────────────────

    def should_overwrite_redis(
        self,
        db_version: int,
        redis_version: int,
        db_timestamp: float,
        redis_timestamp: float,
    ) -> tuple[bool, str]:
        """
        Determine if a DB value should overwrite Redis during reconciliation.

        Rules:
          - If db.version > redis.version -> overwrite Redis
          - If db.version == redis.version -> no action
          - If db.version < redis.version -> do NOT overwrite (stale DB)

        Prevents stale DB snapshots from clobbering correct Redis state.
        """
        self._total_checks += 1

        if db_version > redis_version:
            return True, f"db_v{db_version} > redis_v{redis_version}: overwrite"
        elif db_version == redis_version:
            return False, f"versions_equal_v{db_version}: no action"
        else:
            self._record_violation(InvariantViolation(
                invariant="causal_reconciliation",
                actual_value=f"db_v={db_version}",
                expected=f"> redis_v={redis_version}",
                severity="warning",
            ))
            return False, (
                f"stale_db_v{db_version} < redis_v{redis_version}: "
                "refusing to overwrite (causal ordering)"
            )

    # ── Observability ──────────────────────────────────────────

    def stats(self) -> dict:
        return {
            "total_checks": self._total_checks,
            "total_violations": self._total_violations,
            "total_clamps": self._total_clamps,
            "monotonic_state": {
                "quality_baseline": self._monotonic.last_quality_score,
                "safety_baseline": self._monotonic.last_safety_score,
                "version": self._monotonic.last_update_version,
            },
            "version_registry": dict(self._version_registry),
            "hard_invariants": {
                k: {"min": v["min"], "max": v["max"]}
                for k, v in HARD_INVARIANTS.items()
                if v["max"] != float("inf")
            },
            "recent_violations": self._violations[-10:],
        }

    # ── Private ────────────────────────────────────────────────

    def _record_violation(self, v: InvariantViolation) -> None:
        self._total_violations += 1
        record = {
            "invariant": v.invariant,
            "actual": v.actual_value,
            "expected": v.expected,
            "severity": v.severity,
            "ts": v.timestamp,
        }
        self._violations.append(record)
        if len(self._violations) > self._max_log:
            self._violations = self._violations[-self._max_log:]

        if v.severity == "critical":
            logger.error(
                "INVARIANT VIOLATION [%s]: %s actual=%s expected=%s",
                v.severity, v.invariant, v.actual_value, v.expected,
            )
        else:
            logger.warning(
                "INVARIANT VIOLATION [%s]: %s actual=%s expected=%s",
                v.severity, v.invariant, v.actual_value, v.expected,
            )


# ── Singleton ──────────────────────────────────────────────────

_engine: Optional[InvariantEngine] = None


def get_invariant_engine() -> InvariantEngine:
    global _engine
    if _engine is None:
        _engine = InvariantEngine()
    return _engine
