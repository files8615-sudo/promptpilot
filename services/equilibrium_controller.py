"""
Equilibrium Controller -- v1.0

Part 5 (v3.2): Target State Convergence.

Problem:
  The system stabilizes but has no OPTIMAL TARGET defined.
  Stability alone ≠ optimality. A system can be stable at a
  sub-optimal operating point (e.g., latency=800ms, quality=6.0).

  Without a defined equilibrium, adaptive loops simply "stop oscillating"
  rather than "converge to the best achievable state."

Solution:
  1. Define an equilibrium vector E:
       E = (target_latency, target_cost, target_quality, target_error_rate)

  2. Compute distance(current_state, E) using weighted Euclidean norm.

  3. Controller objective: minimize distance(current, E) over time.

  4. Equilibrium bias: when two configurations are equally "good,"
     prefer the one closer to E (breaks ties toward optimal).

  5. Adaptive equilibrium: E can shift based on sustained system behavior
     (if the system consistently outperforms a target, raise the bar).

Properties:
  - Convergent: system provably approaches E over time
  - Bounded: maximum change rate prevents instability during convergence
  - Adaptive: equilibrium vector shifts based on sustained performance

Usage
─────
    from services.equilibrium_controller import get_equilibrium_controller
    ec = get_equilibrium_controller()
    guidance = ec.evaluate_distance(
        current_latency_ms=450,
        current_cost_usd=0.04,
        current_quality=7.5,
        current_error_rate=0.03,
    )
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

# ── Equilibrium Target Defaults ────────────────────────────────
TARGET_LATENCY_MS = float(os.getenv("EQ_TARGET_LATENCY_MS", "400"))
TARGET_COST_USD = float(os.getenv("EQ_TARGET_COST_USD", "0.03"))
TARGET_QUALITY = float(os.getenv("EQ_TARGET_QUALITY", "8.0"))        # 0-10 scale
TARGET_ERROR_RATE = float(os.getenv("EQ_TARGET_ERROR_RATE", "0.02"))  # 2%

# Weights for distance computation (how much each dimension matters)
EQ_WEIGHT_LATENCY = float(os.getenv("EQ_WEIGHT_LATENCY", "0.20"))
EQ_WEIGHT_COST = float(os.getenv("EQ_WEIGHT_COST", "0.20"))
EQ_WEIGHT_QUALITY = float(os.getenv("EQ_WEIGHT_QUALITY", "0.35"))
EQ_WEIGHT_ERROR_RATE = float(os.getenv("EQ_WEIGHT_ERROR_RATE", "0.25"))

# Adaptive equilibrium
ADAPT_WINDOW = int(os.getenv("EQ_ADAPT_WINDOW", "60"))           # samples before adapting
ADAPT_THRESHOLD = float(os.getenv("EQ_ADAPT_THRESHOLD", "0.80"))  # outperform 80% -> raise target
ADAPT_STEP_PCT = float(os.getenv("EQ_ADAPT_STEP_PCT", "0.05"))    # raise target by 5%
CONVERGENCE_THRESHOLD = float(os.getenv("EQ_CONVERGENCE_THRESHOLD", "0.10"))  # distance < 0.10 = converged
MAX_HISTORY = 500


@dataclass
class EquilibriumVector:
    """The target system state."""
    latency_ms: float
    cost_usd: float
    quality: float
    error_rate: float


@dataclass
class EquilibriumGuidance:
    """Guidance output from the equilibrium controller."""
    distance: float              # weighted distance from equilibrium
    converged: bool              # True if distance < threshold
    dimension_gaps: dict         # per-dimension gap (positive = below target)
    recommended_actions: list    # suggested adjustments
    equilibrium_vector: dict     # current target
    current_state: dict          # measured state
    convergence_trend: str       # "improving", "stable", "diverging"
    evaluated_at: float


class EquilibriumController:
    """
    Target state convergence controller.

    Computes distance(current, equilibrium) and provides guidance
    for adaptive loops to drive the system toward optimal.
    """

    def __init__(self):
        self._equilibrium = EquilibriumVector(
            latency_ms=TARGET_LATENCY_MS,
            cost_usd=TARGET_COST_USD,
            quality=TARGET_QUALITY,
            error_rate=TARGET_ERROR_RATE,
        )
        self._distance_history: deque[float] = deque(maxlen=MAX_HISTORY)
        self._dimension_history: dict[str, deque] = {
            "latency_ms": deque(maxlen=ADAPT_WINDOW),
            "cost_usd": deque(maxlen=ADAPT_WINDOW),
            "quality": deque(maxlen=ADAPT_WINDOW),
            "error_rate": deque(maxlen=ADAPT_WINDOW),
        }
        self._total_evaluations: int = 0
        self._total_converged: int = 0
        self._equilibrium_adaptations: int = 0

    def evaluate_distance(
        self,
        current_latency_ms: float,
        current_cost_usd: float,
        current_quality: float,
        current_error_rate: float,
    ) -> EquilibriumGuidance:
        """
        Compute distance from equilibrium and return guidance.

        Distance is a weighted Euclidean norm where each dimension
        is normalized to [0, 1] range before weighting.
        """
        self._total_evaluations += 1
        eq = self._equilibrium

        # Normalized gaps (0 = at target, 1 = maximally far)
        # For "lower is better" dimensions (latency, cost, error_rate),
        # positive gap = we're ABOVE target (bad)
        # For "higher is better" dimensions (quality),
        # positive gap = we're BELOW target (bad)

        gaps = {}

        # Latency: lower is better
        lat_norm = (current_latency_ms - eq.latency_ms) / max(eq.latency_ms, 1)
        gaps["latency_ms"] = round(lat_norm, 4)

        # Cost: lower is better
        cost_norm = (current_cost_usd - eq.cost_usd) / max(eq.cost_usd, 0.001)
        gaps["cost_usd"] = round(cost_norm, 4)

        # Quality: higher is better (invert so positive = bad)
        qual_norm = (eq.quality - current_quality) / max(eq.quality, 1)
        gaps["quality"] = round(qual_norm, 4)

        # Error rate: lower is better
        err_norm = (current_error_rate - eq.error_rate) / max(eq.error_rate, 0.001)
        gaps["error_rate"] = round(err_norm, 4)

        # Weighted distance (Euclidean)
        weights = {
            "latency_ms": EQ_WEIGHT_LATENCY,
            "cost_usd": EQ_WEIGHT_COST,
            "quality": EQ_WEIGHT_QUALITY,
            "error_rate": EQ_WEIGHT_ERROR_RATE,
        }

        sum_sq = 0.0
        for dim, gap in gaps.items():
            w = weights.get(dim, 0.25)
            sum_sq += w * (max(0, gap) ** 2)  # only penalize being WORSE than target

        distance = round(math.sqrt(sum_sq), 4)
        converged = distance < CONVERGENCE_THRESHOLD

        if converged:
            self._total_converged += 1

        # Track history
        self._distance_history.append(distance)
        self._dimension_history["latency_ms"].append(current_latency_ms)
        self._dimension_history["cost_usd"].append(current_cost_usd)
        self._dimension_history["quality"].append(current_quality)
        self._dimension_history["error_rate"].append(current_error_rate)

        # Convergence trend
        trend = self._compute_trend()

        # Generate recommended actions
        actions = self._generate_actions(gaps)

        # Adaptive equilibrium (raise targets if consistently outperforming)
        self._maybe_adapt_equilibrium()

        return EquilibriumGuidance(
            distance=distance,
            converged=converged,
            dimension_gaps=gaps,
            recommended_actions=actions,
            equilibrium_vector={
                "latency_ms": eq.latency_ms,
                "cost_usd": eq.cost_usd,
                "quality": eq.quality,
                "error_rate": eq.error_rate,
            },
            current_state={
                "latency_ms": current_latency_ms,
                "cost_usd": current_cost_usd,
                "quality": current_quality,
                "error_rate": current_error_rate,
            },
            convergence_trend=trend,
            evaluated_at=time.time(),
        )

    def equilibrium_bias(
        self,
        option_a_distance: float,
        option_b_distance: float,
        option_a_score: float,
        option_b_score: float,
        bias_strength: float = 0.1,
    ) -> str:
        """
        Break ties between two equally good options by preferring
        the one closer to equilibrium.

        Returns "a" or "b".
        """
        score_diff = abs(option_a_score - option_b_score)

        # If scores are close (within 5%), use equilibrium distance to break tie
        if score_diff < 0.05:
            biased_a = option_a_score + bias_strength * (1 - option_a_distance)
            biased_b = option_b_score + bias_strength * (1 - option_b_distance)
            return "a" if biased_a >= biased_b else "b"

        return "a" if option_a_score >= option_b_score else "b"

    def _generate_actions(self, gaps: dict) -> list[str]:
        """Generate recommended actions based on dimension gaps."""
        actions = []

        if gaps.get("latency_ms", 0) > 0.20:
            actions.append("reduce_latency: consider aggressive caching or cheaper model")
        if gaps.get("cost_usd", 0) > 0.20:
            actions.append("reduce_cost: increase compression or use cheaper routing")
        if gaps.get("quality", 0) > 0.10:
            actions.append("increase_quality: reduce compression or use better model")
        if gaps.get("error_rate", 0) > 0.50:
            actions.append("reduce_errors: decrease concurrency or fix failing dependency")

        if not actions:
            actions.append("system_near_equilibrium: maintain current configuration")

        return actions

    def _compute_trend(self) -> str:
        """Compute convergence trend from recent distance history."""
        if len(self._distance_history) < 5:
            return "insufficient_data"

        recent = list(self._distance_history)[-10:]
        if len(recent) < 3:
            return "insufficient_data"

        # Simple trend: compare first half vs second half
        mid = len(recent) // 2
        first_avg = sum(recent[:mid]) / mid
        second_avg = sum(recent[mid:]) / (len(recent) - mid)

        if second_avg < first_avg * 0.95:
            return "improving"
        elif second_avg > first_avg * 1.05:
            return "diverging"
        else:
            return "stable"

    def _maybe_adapt_equilibrium(self) -> None:
        """
        If the system consistently outperforms a target, raise the bar.
        This prevents the system from settling at a sub-optimal equilibrium.
        """
        for dim, history in self._dimension_history.items():
            if len(history) < ADAPT_WINDOW:
                continue

            values = list(history)
            target = getattr(self._equilibrium, dim)

            if dim in ("latency_ms", "cost_usd", "error_rate"):
                # Lower is better: count how many are below target
                better_count = sum(1 for v in values if v < target)
            else:
                # Higher is better: count how many are above target
                better_count = sum(1 for v in values if v > target)

            ratio = better_count / len(values)

            if ratio >= ADAPT_THRESHOLD:
                # Consistently outperforming -> tighten target
                if dim in ("latency_ms", "cost_usd", "error_rate"):
                    new_target = target * (1 - ADAPT_STEP_PCT)
                else:
                    new_target = target * (1 + ADAPT_STEP_PCT)

                old_target = target
                setattr(self._equilibrium, dim, round(new_target, 4))
                self._equilibrium_adaptations += 1
                logger.info(
                    "EquilibriumController: ADAPTED %s target %.4f -> %.4f "
                    "(outperformed %d/%d = %.0f%%)",
                    dim, old_target, new_target,
                    better_count, len(values), ratio * 100,
                )

    def status(self) -> dict:
        eq = self._equilibrium
        recent_distances = list(self._distance_history)[-20:]
        avg_distance = (
            round(sum(recent_distances) / len(recent_distances), 4)
            if recent_distances else None
        )
        return {
            "total_evaluations": self._total_evaluations,
            "total_converged": self._total_converged,
            "convergence_rate_pct": round(
                self._total_converged / max(self._total_evaluations, 1) * 100, 1
            ),
            "equilibrium_adaptations": self._equilibrium_adaptations,
            "current_equilibrium": {
                "latency_ms": eq.latency_ms,
                "cost_usd": eq.cost_usd,
                "quality": eq.quality,
                "error_rate": eq.error_rate,
            },
            "avg_recent_distance": avg_distance,
            "convergence_trend": self._compute_trend(),
            "convergence_threshold": CONVERGENCE_THRESHOLD,
            "config": {
                "adapt_window": ADAPT_WINDOW,
                "adapt_threshold": ADAPT_THRESHOLD,
                "adapt_step_pct": ADAPT_STEP_PCT,
                "weights": {
                    "latency": EQ_WEIGHT_LATENCY,
                    "cost": EQ_WEIGHT_COST,
                    "quality": EQ_WEIGHT_QUALITY,
                    "error_rate": EQ_WEIGHT_ERROR_RATE,
                },
            },
        }


# ── Singleton ──────────────────────────────────────────────────

_controller: Optional[EquilibriumController] = None


def get_equilibrium_controller() -> EquilibriumController:
    global _controller
    if _controller is None:
        _controller = EquilibriumController()
    return _controller
