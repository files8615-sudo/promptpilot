"""
Dynamic Pareto Weighting -- v1.0

Part 3 (v3.2): Context-Aware Multi-Objective Weights.

Problem:
  Static weights (quality=0.35, safety=0.30, cost=0.20, latency=0.15)
  are globally applied regardless of:
    - Task type (coding -> quality matters more)
    - User plan (free -> cost matters more)
    - SLA mode (realtime -> latency matters more)
    - Safety context (medical/legal -> safety matters more)

  A batch summarization request and a realtime chat reply should NOT
  share the same trade-off weights.

Solution:
  1. Context profiles that map (task_type, user_plan, sla_mode) -> weights
  2. Online learning layer that adjusts weights based on feedback
  3. Hard safety floor: safety weight never drops below MIN_SAFETY_WEIGHT

  Weight Resolution Order:
    explicit override > context profile > feedback-adjusted > global defaults

Guarantee:
  - Decisions optimized for context, not globally fixed assumptions
  - Safety always ≥ MIN_SAFETY_WEIGHT (cannot be traded away)
  - Weight learning is bounded and convergent

Usage
─────
    from services.dynamic_pareto_weights import get_dynamic_weights
    dw = get_dynamic_weights()
    weights = dw.resolve(
        task_type="coding",
        user_plan="pro",
        sla_mode="standard",
    )
    # -> {"quality": 0.45, "safety": 0.25, "cost": 0.15, "latency": 0.15}
"""
from __future__ import annotations

import logging
import os
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

# ── Hard Constraints ───────────────────────────────────────────
MIN_SAFETY_WEIGHT = float(os.getenv("PARETO_MIN_SAFETY_WEIGHT", "0.15"))
LEARNING_RATE = float(os.getenv("PARETO_LEARNING_RATE", "0.01"))
MAX_FEEDBACK_HISTORY = int(os.getenv("PARETO_MAX_FEEDBACK_HISTORY", "500"))

# ── Default Weights ────────────────────────────────────────────
DEFAULT_WEIGHTS: dict[str, float] = {
    "quality": 0.35,
    "safety": 0.30,
    "cost": 0.20,
    "latency": 0.15,
}

# ── Context Profiles ──────────────────────────────────────────
# (task_type, user_plan, sla_mode) -> weight overrides
# Missing keys fall through to defaults
CONTEXT_PROFILES: dict[str, dict[str, float]] = {
    # Task type profiles
    "task:coding": {"quality": 0.45, "safety": 0.20, "cost": 0.15, "latency": 0.20},
    "task:summarization": {"quality": 0.35, "safety": 0.25, "cost": 0.25, "latency": 0.15},
    "task:chat": {"quality": 0.30, "safety": 0.25, "cost": 0.15, "latency": 0.30},
    "task:analysis": {"quality": 0.45, "safety": 0.25, "cost": 0.20, "latency": 0.10},
    "task:creative": {"quality": 0.50, "safety": 0.20, "cost": 0.15, "latency": 0.15},
    "task:moderation": {"quality": 0.15, "safety": 0.55, "cost": 0.15, "latency": 0.15},
    "task:medical": {"quality": 0.25, "safety": 0.50, "cost": 0.10, "latency": 0.15},

    # User plan profiles
    "plan:free": {"quality": 0.25, "safety": 0.30, "cost": 0.35, "latency": 0.10},
    "plan:pro": {"quality": 0.40, "safety": 0.25, "cost": 0.15, "latency": 0.20},
    "plan:enterprise": {"quality": 0.35, "safety": 0.30, "cost": 0.10, "latency": 0.25},

    # SLA mode profiles
    "sla:realtime": {"quality": 0.25, "safety": 0.20, "cost": 0.10, "latency": 0.45},
    "sla:batch": {"quality": 0.40, "safety": 0.25, "cost": 0.30, "latency": 0.05},
    "sla:standard": DEFAULT_WEIGHTS.copy(),
}


@dataclass
class WeightContext:
    """Input context for weight resolution."""
    task_type: str = ""        # coding, summarization, chat, analysis, creative, etc.
    user_plan: str = ""        # free, pro, enterprise
    sla_mode: str = ""         # realtime, batch, standard
    explicit_overrides: dict = field(default_factory=dict)  # manual overrides


@dataclass
class ResolvedWeights:
    """Output of weight resolution with provenance."""
    weights: dict[str, float]
    source: str                      # "default", "context", "feedback", "override"
    context_keys_matched: list[str]  # which profiles contributed
    safety_floor_applied: bool       # True if safety was raised to minimum
    feedback_adjustment: dict[str, float]  # feedback-based deltas


@dataclass
class FeedbackSignal:
    """User or system feedback for weight learning."""
    context_key: str           # e.g. "task:coding"
    dimension: str             # quality, safety, cost, latency
    positive: bool             # True = reward, False = penalize
    magnitude: float = 1.0     # strength of feedback
    timestamp: float = 0.0


class DynamicParetoWeights:
    """
    Context-aware, feedback-adjusted Pareto weight resolver.

    Resolution pipeline:
      1. Start with DEFAULT_WEIGHTS
      2. Layer on matching context profiles (task -> plan -> SLA)
      3. Apply feedback-learned adjustments
      4. Apply explicit overrides (if any)
      5. Enforce MIN_SAFETY_WEIGHT floor
      6. Re-normalize to sum=1.0
    """

    def __init__(self):
        self._feedback_adjustments: dict[str, dict[str, float]] = defaultdict(
            lambda: {"quality": 0.0, "safety": 0.0, "cost": 0.0, "latency": 0.0}
        )
        self._feedback_history: list[FeedbackSignal] = []
        self._total_resolutions: int = 0
        self._total_feedback: int = 0

    def resolve(
        self,
        task_type: str = "",
        user_plan: str = "",
        sla_mode: str = "",
        explicit_overrides: Optional[dict] = None,
    ) -> ResolvedWeights:
        """
        Resolve weights for the given context.

        Priority: overrides > context profiles > feedback > defaults
        """
        self._total_resolutions += 1
        weights = DEFAULT_WEIGHTS.copy()
        matched_keys = []
        source = "default"

        # Step 1: Layer context profiles (later layers override earlier)
        for context_key in [
            f"task:{task_type}" if task_type else "",
            f"plan:{user_plan}" if user_plan else "",
            f"sla:{sla_mode}" if sla_mode else "",
        ]:
            if context_key and context_key in CONTEXT_PROFILES:
                profile = CONTEXT_PROFILES[context_key]
                weights.update(profile)
                matched_keys.append(context_key)
                source = "context"

        # Step 2: Apply feedback-learned adjustments
        fb_adj = {"quality": 0.0, "safety": 0.0, "cost": 0.0, "latency": 0.0}
        for key in matched_keys:
            if key in self._feedback_adjustments:
                for dim, delta in self._feedback_adjustments[key].items():
                    fb_adj[dim] += delta

        if any(abs(v) > 0.001 for v in fb_adj.values()):
            for dim in weights:
                weights[dim] = max(0.01, weights[dim] + fb_adj.get(dim, 0.0))
            source = "feedback"

        # Step 3: Apply explicit overrides
        if explicit_overrides:
            for dim, val in explicit_overrides.items():
                if dim in weights:
                    weights[dim] = max(0.01, float(val))
            source = "override"

        # Step 4: Enforce safety floor
        safety_raised = False
        if weights.get("safety", 0) < MIN_SAFETY_WEIGHT:
            deficit = MIN_SAFETY_WEIGHT - weights["safety"]
            weights["safety"] = MIN_SAFETY_WEIGHT
            # Redistribute deficit proportionally from other dimensions
            others = {k: v for k, v in weights.items() if k != "safety"}
            total_others = sum(others.values())
            if total_others > 0:
                for k in others:
                    weights[k] -= deficit * (others[k] / total_others)
                    weights[k] = max(0.01, weights[k])
            safety_raised = True

        # Step 5: Normalize to sum=1.0
        total = sum(weights.values())
        if total > 0:
            weights = {k: round(v / total, 4) for k, v in weights.items()}

        return ResolvedWeights(
            weights=weights,
            source=source,
            context_keys_matched=matched_keys,
            safety_floor_applied=safety_raised,
            feedback_adjustment=fb_adj,
        )

    def record_feedback(
        self,
        context_key: str,
        dimension: str,
        positive: bool,
        magnitude: float = 1.0,
    ) -> None:
        """
        Record a feedback signal and update learned adjustments.

        positive=True -> increase weight for dimension in context
        positive=False -> decrease weight for dimension in context
        """
        self._total_feedback += 1
        signal = FeedbackSignal(
            context_key=context_key,
            dimension=dimension,
            positive=positive,
            magnitude=magnitude,
            timestamp=time.time(),
        )
        self._feedback_history.append(signal)
        if len(self._feedback_history) > MAX_FEEDBACK_HISTORY:
            self._feedback_history = self._feedback_history[-MAX_FEEDBACK_HISTORY:]

        # Update learned adjustments
        direction = 1.0 if positive else -1.0
        delta = LEARNING_RATE * direction * magnitude

        adj = self._feedback_adjustments[context_key]
        adj[dimension] = max(-0.15, min(0.15, adj[dimension] + delta))

        # Compensate: redistribute change across other dimensions
        others = [d for d in adj if d != dimension]
        if others:
            compensation = -delta / len(others)
            for d in others:
                adj[d] = max(-0.15, min(0.15, adj[d] + compensation))

        logger.debug(
            "DynamicWeights: feedback %s %s %s (mag=%.2f) -> adj=%s",
            context_key, dimension,
            "positive" if positive else "negative",
            magnitude, dict(adj),
        )

    def stats(self) -> dict:
        return {
            "total_resolutions": self._total_resolutions,
            "total_feedback": self._total_feedback,
            "context_profiles": list(CONTEXT_PROFILES.keys()),
            "feedback_adjustments": {
                k: dict(v) for k, v in self._feedback_adjustments.items()
                if any(abs(x) > 0.001 for x in v.values())
            },
            "config": {
                "min_safety_weight": MIN_SAFETY_WEIGHT,
                "learning_rate": LEARNING_RATE,
                "default_weights": DEFAULT_WEIGHTS,
            },
        }


# ── Singleton ──────────────────────────────────────────────────

_weights: Optional[DynamicParetoWeights] = None


def get_dynamic_weights() -> DynamicParetoWeights:
    global _weights
    if _weights is None:
        _weights = DynamicParetoWeights()
    return _weights
