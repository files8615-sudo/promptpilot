"""
Pareto Decision Guard -- v1.0

Part 3: Multi-objective decision validation.

Every system decision is validated against FOUR objectives simultaneously:
  1. Quality   (prompt output quality score)
  2. Safety    (content safety / compliance score)
  3. Cost      (USD cost of the operation)
  4. Latency   (response time in ms)

Accept only if:
  - Pareto improvement (at least one metric improves, none degrades), OR
  - Within bounded trade-off envelope (one metric degrades by ≤ threshold
    only if another improves by ≥ compensating amount)

Reject:
  - Improvements in one dimension that cause disproportionate degradation
    in another (e.g., quality +5% but cost +50% = reject)

Usage
─────
    from services.pareto_guard import get_pareto_guard

    guard = get_pareto_guard()
    verdict = guard.evaluate(
        current=ObjectiveVector(quality=8.0, safety=0.95, cost=0.03, latency=450),
        proposed=ObjectiveVector(quality=8.2, safety=0.94, cost=0.04, latency=400),
    )
    if not verdict.accepted:
        reject_change(verdict.reason)
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

# ── Trade-off Envelope Bounds ──────────────────────────────────
# Maximum allowable degradation in each dimension (relative)
MAX_QUALITY_DEGRADATION = float(os.getenv("PARETO_MAX_QUALITY_DEG", "0.05"))     # 5%
MAX_SAFETY_DEGRADATION = float(os.getenv("PARETO_MAX_SAFETY_DEG", "0.02"))       # 2%
MAX_COST_INCREASE = float(os.getenv("PARETO_MAX_COST_INCREASE", "0.15"))         # 15%
MAX_LATENCY_INCREASE = float(os.getenv("PARETO_MAX_LATENCY_INCREASE", "0.20"))   # 20%

# Weights for trade-off scoring (higher = more important)
WEIGHT_QUALITY = float(os.getenv("PARETO_WEIGHT_QUALITY", "0.35"))
WEIGHT_SAFETY = float(os.getenv("PARETO_WEIGHT_SAFETY", "0.30"))
WEIGHT_COST = float(os.getenv("PARETO_WEIGHT_COST", "0.20"))
WEIGHT_LATENCY = float(os.getenv("PARETO_WEIGHT_LATENCY", "0.15"))

MIN_NET_IMPROVEMENT = float(os.getenv("PARETO_MIN_NET_IMPROVEMENT", "-0.02"))  # allow 2% net regression


@dataclass
class ObjectiveVector:
    """Multi-objective metrics for a system state or decision."""
    quality: float     # 0-10 scale
    safety: float      # 0-1 scale
    cost_usd: float    # absolute cost
    latency_ms: float  # absolute latency


@dataclass
class DimensionDelta:
    """Per-dimension change analysis."""
    dimension: str
    current: float
    proposed: float
    delta_abs: float
    delta_pct: float
    improved: bool
    degraded: bool
    within_envelope: bool
    max_allowed_degradation: float


@dataclass
class ParetoVerdict:
    """Result of multi-objective evaluation."""
    accepted: bool
    is_pareto_improvement: bool
    is_within_envelope: bool
    reason: str
    net_weighted_score: float        # positive = net improvement
    dimensions: list[DimensionDelta]
    trade_off_violations: list[str]
    evaluated_at: float


class ParetoGuard:
    """
    Multi-objective decision gate.

    Validates that proposed changes don't disproportionately
    degrade any dimension, even if other dimensions improve.
    """

    def __init__(self):
        self._total_evaluations: int = 0
        self._total_accepts: int = 0
        self._total_rejects: int = 0
        self._pareto_improvements: int = 0
        self._envelope_accepts: int = 0

    def evaluate(
        self,
        current: ObjectiveVector,
        proposed: ObjectiveVector,
        task_type: str = "",
        user_plan: str = "",
        sla_mode: str = "",
    ) -> ParetoVerdict:
        """
        Evaluate a proposed change against all four objectives.

        Decision logic:
          1. Compute per-dimension deltas
          2. Check if Pareto improvement (no dimension degrades)
          3. If not Pareto, check if within trade-off envelope
          4. Compute weighted net score for explainability
        """
        self._total_evaluations += 1

        dimensions = self._compute_dimensions(current, proposed)
        violations = []

        # Check 1: Pure Pareto improvement?
        degraded_dims = [d for d in dimensions if d.degraded]
        improved_dims = [d for d in dimensions if d.improved]
        is_pareto = len(degraded_dims) == 0 and len(improved_dims) > 0

        if is_pareto:
            self._pareto_improvements += 1
            self._total_accepts += 1
            return ParetoVerdict(
                accepted=True,
                is_pareto_improvement=True,
                is_within_envelope=True,
                reason="pareto_improvement",
                net_weighted_score=self._compute_weighted_score(
                    dimensions, task_type, user_plan, sla_mode,
                ),
                dimensions=dimensions,
                trade_off_violations=[],
                evaluated_at=time.time(),
            )

        # Check 2: Within trade-off envelope?
        for d in degraded_dims:
            if not d.within_envelope:
                violations.append(
                    f"{d.dimension}_degradation={d.delta_pct:+.1f}% "
                    f"exceeds max={d.max_allowed_degradation*100:.0f}%"
                )

        # Check 3: Net weighted improvement must be non-negative
        net_score = self._compute_weighted_score(
            dimensions, task_type, user_plan, sla_mode,
        )
        if net_score < MIN_NET_IMPROVEMENT:
            violations.append(
                f"net_weighted_score={net_score:+.4f} < min={MIN_NET_IMPROVEMENT}"
            )

        is_within = len(violations) == 0

        if is_within:
            self._envelope_accepts += 1
            self._total_accepts += 1
        else:
            self._total_rejects += 1

        reason = "; ".join(violations) if violations else "within_trade_off_envelope"

        return ParetoVerdict(
            accepted=is_within,
            is_pareto_improvement=False,
            is_within_envelope=is_within,
            reason=reason,
            net_weighted_score=round(net_score, 4),
            dimensions=dimensions,
            trade_off_violations=violations,
            evaluated_at=time.time(),
        )

    def stats(self) -> dict:
        return {
            "total_evaluations": self._total_evaluations,
            "total_accepts": self._total_accepts,
            "total_rejects": self._total_rejects,
            "pareto_improvements": self._pareto_improvements,
            "envelope_accepts": self._envelope_accepts,
            "accept_rate_pct": round(
                self._total_accepts / max(self._total_evaluations, 1) * 100, 1
            ),
            "weights": {
                "quality": WEIGHT_QUALITY,
                "safety": WEIGHT_SAFETY,
                "cost": WEIGHT_COST,
                "latency": WEIGHT_LATENCY,
            },
            "envelope_bounds": {
                "max_quality_degradation": MAX_QUALITY_DEGRADATION,
                "max_safety_degradation": MAX_SAFETY_DEGRADATION,
                "max_cost_increase": MAX_COST_INCREASE,
                "max_latency_increase": MAX_LATENCY_INCREASE,
            },
        }

    # ── Private ────────────────────────────────────────────────

    def _compute_dimensions(
        self,
        current: ObjectiveVector,
        proposed: ObjectiveVector,
    ) -> list[DimensionDelta]:
        """Compute per-dimension analysis."""
        configs = [
            ("quality", current.quality, proposed.quality,
             MAX_QUALITY_DEGRADATION, True),   # higher is better
            ("safety", current.safety, proposed.safety,
             MAX_SAFETY_DEGRADATION, True),    # higher is better
            ("cost_usd", current.cost_usd, proposed.cost_usd,
             MAX_COST_INCREASE, False),        # lower is better
            ("latency_ms", current.latency_ms, proposed.latency_ms,
             MAX_LATENCY_INCREASE, False),     # lower is better
        ]

        results = []
        for name, cur, prop, max_deg, higher_is_better in configs:
            delta_abs = prop - cur
            delta_pct = delta_abs / max(abs(cur), 0.0001)

            if higher_is_better:
                improved = delta_abs > 0.001
                degraded = delta_abs < -0.001
                within = abs(delta_pct) <= max_deg if degraded else True
            else:
                improved = delta_abs < -0.001
                degraded = delta_abs > 0.001
                within = abs(delta_pct) <= max_deg if degraded else True

            results.append(DimensionDelta(
                dimension=name,
                current=round(cur, 4),
                proposed=round(prop, 4),
                delta_abs=round(delta_abs, 4),
                delta_pct=round(delta_pct * 100, 2),
                improved=improved,
                degraded=degraded,
                within_envelope=within,
                max_allowed_degradation=max_deg,
            ))

        return results

    def _compute_weighted_score(
        self,
        dimensions: list[DimensionDelta],
        task_type: str = "",
        user_plan: str = "",
        sla_mode: str = "",
    ) -> float:
        """Compute weighted improvement score across all dimensions."""
        # Attempt to use dynamic weights (context-aware)
        weights = {
            "quality": WEIGHT_QUALITY,
            "safety": WEIGHT_SAFETY,
            "cost_usd": WEIGHT_COST,
            "latency_ms": WEIGHT_LATENCY,
        }
        try:
            from services.dynamic_pareto_weights import get_dynamic_weights
            dw = get_dynamic_weights()
            resolved = dw.resolve(
                task_type=task_type,
                user_plan=user_plan,
                sla_mode=sla_mode,
            )
            rw = resolved.weights
            weights = {
                "quality": rw.get("quality", WEIGHT_QUALITY),
                "safety": rw.get("safety", WEIGHT_SAFETY),
                "cost_usd": rw.get("cost", WEIGHT_COST),
                "latency_ms": rw.get("latency", WEIGHT_LATENCY),
            }
        except ImportError:
            pass  # dynamic weights not available, use static defaults

        # For cost and latency, invert the sign (lower is better)
        invert = {"cost_usd", "latency_ms"}

        total = 0.0
        for d in dimensions:
            w = weights.get(d.dimension, 0.0)
            pct = d.delta_pct / 100.0
            if d.dimension in invert:
                pct = -pct  # make positive pct = improvement
            total += w * pct

        return total


# ── Singleton ──────────────────────────────────────────────────

_guard: Optional[ParetoGuard] = None


def get_pareto_guard() -> ParetoGuard:
    global _guard
    if _guard is None:
        _guard = ParetoGuard()
    return _guard
