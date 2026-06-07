"""
services/routing/runtime_learning.py
──────────────────────────────────────
P10 Runtime Learning Layer

Continuously tunes routing weight vectors based on observed outcomes, making
the orchestration system smarter over time rather than relying on fixed weights.

What it learns:
  Per (tenant_key, intent_class) combination:
    - cost_weight      — how much to prefer cheaper models
    - latency_weight   — how much to prefer faster models
    - quality_weight   — how much to prefer higher-quality models
    - reliability_weight — how much to prefer more stable providers

How it learns:
  After each inference, the outcome (success, latency, cost) is fed back.
  The learner adjusts weights using exponential moving averages:
    - If a cheap model produced good outcomes → cost_weight increases slightly
    - If latency SLO was missed → latency_weight increases
    - If a retry occurred → quality_weight increases
  Weights decay toward sensible defaults when evidence is sparse (natural decay).

Design constraints:
  • All updates are async-safe — never block the hot path
  • Thread-safe in-memory storage (Redis backend planned for production)
  • Hard bounds on all weights to prevent runaway optimization
  • Per-tenant isolation — one org's preferences don't bleed into another's
"""
from __future__ import annotations

import threading
import time
import logging
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

from services.routing.prompt_intent import PromptIntent

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────────────────────

# Default weight vector — matches WeightConfig in dynamic_weighter.py
DEFAULT_COST_WEIGHT        = 0.35
DEFAULT_LATENCY_WEIGHT     = 0.30
DEFAULT_RELIABILITY_WEIGHT = 0.25
DEFAULT_QUALITY_WEIGHT     = 0.10

# EMA alpha for learning — how quickly to adapt (lower = more stable, slower)
LEARNING_ALPHA = 0.05

# Hard bounds: weights may not leave these ranges
WEIGHT_MIN = 0.05
WEIGHT_MAX = 0.60

# Decay rate: nudge back toward defaults per N observations
DECAY_ALPHA    = 0.02
DECAY_EVERY_N  = 50      # decay toward default every 50 samples (sparse data)

# Minimum samples before learned weights take effect
MIN_SAMPLES = 10


# ── Data models ────────────────────────────────────────────────────────────────

@dataclass
class WeightVector:
    """A learned routing weight vector for a specific (tenant, intent) context."""
    cost_weight:        float = DEFAULT_COST_WEIGHT
    latency_weight:     float = DEFAULT_LATENCY_WEIGHT
    reliability_weight: float = DEFAULT_RELIABILITY_WEIGHT
    quality_weight:     float = DEFAULT_QUALITY_WEIGHT

    # Tracking
    sample_count:       int   = 0
    last_updated:       float = field(default_factory=time.time)

    def normalize(self) -> None:
        """Clamp weights to valid range and renormalize so they sum to ~1.0."""
        self.cost_weight        = max(WEIGHT_MIN, min(WEIGHT_MAX, self.cost_weight))
        self.latency_weight     = max(WEIGHT_MIN, min(WEIGHT_MAX, self.latency_weight))
        self.reliability_weight = max(WEIGHT_MIN, min(WEIGHT_MAX, self.reliability_weight))
        self.quality_weight     = max(WEIGHT_MIN, min(WEIGHT_MAX, self.quality_weight))
        total = self.cost_weight + self.latency_weight + self.reliability_weight + self.quality_weight
        if total > 0:
            self.cost_weight        /= total
            self.latency_weight     /= total
            self.reliability_weight /= total
            self.quality_weight     /= total

    def to_dict(self) -> dict:
        return {
            "cost_weight":        round(self.cost_weight, 4),
            "latency_weight":     round(self.latency_weight, 4),
            "reliability_weight": round(self.reliability_weight, 4),
            "quality_weight":     round(self.quality_weight, 4),
            "sample_count":       self.sample_count,
            "last_updated":       self.last_updated,
        }


@dataclass
class LearningSignal:
    """Outcome signal submitted to the learning layer after inference."""
    tenant_key:     str                  # org_id or user_id
    intent:         PromptIntent         # classified intent of this request
    provider_id:    str
    success:        bool
    cost_usd:       float
    latency_ms:     float
    had_retry:      bool = False
    latency_slo_ms: float = 2000.0       # the SLO that was in effect


# ── Runtime Learner ────────────────────────────────────────────────────────────

class RuntimeLearner:
    """
    Learns optimal routing weight vectors from observed outcomes.

    Weight updates use EMA: w_new = α × signal + (1 - α) × w_old
    Periodic decay: w_t = β × w_default + (1 - β) × w_t  (prevents overfitting)
    """

    def __init__(self) -> None:
        # (tenant_key, intent) → WeightVector
        self._vectors: Dict[Tuple[str, PromptIntent], WeightVector] = {}
        self._lock = threading.Lock()
        self._total_signals = 0

    # ── Public API ─────────────────────────────────────────────────────────────

    def record_outcome(self, signal: LearningSignal) -> None:
        """
        Non-blocking weight update — safe to call from sync contexts.
        All adjustments are bounded and renormalized.
        """
        key = (signal.tenant_key, signal.intent)
        with self._lock:
            vec = self._vectors.setdefault(key, WeightVector())
            self._update_vector(vec, signal)
            vec.last_updated = time.time()
        self._total_signals += 1

    def get_dynamic_weights(
        self,
        tenant_key: str,
        intent: PromptIntent,
    ) -> Optional[WeightVector]:
        """
        Return the learned weight vector for this (tenant, intent) context.
        Returns None if insufficient data — caller should use defaults.
        """
        key = (tenant_key, intent)
        with self._lock:
            vec = self._vectors.get(key)
        if vec is None or vec.sample_count < MIN_SAMPLES:
            return None
        return vec

    def get_all_vectors(self) -> Dict[str, dict]:
        """Return all learned vectors for observability."""
        with self._lock:
            return {
                f"{k[0]}::{k[1].value}": v.to_dict()
                for k, v in self._vectors.items()
            }

    def get_metrics(self) -> dict:
        with self._lock:
            n_contexts = len(self._vectors)
            mature = sum(1 for v in self._vectors.values() if v.sample_count >= MIN_SAMPLES)
        return {
            "total_signals_processed": self._total_signals,
            "active_contexts":         n_contexts,
            "mature_contexts":         mature,
            "min_samples_threshold":   MIN_SAMPLES,
            "learning_alpha":          LEARNING_ALPHA,
        }

    # ── Internal ────────────────────────────────────────────────────────────────

    def _update_vector(self, vec: WeightVector, signal: LearningSignal) -> None:
        """Apply EMA update to the weight vector based on the observed outcome."""
        vec.sample_count += 1
        a = LEARNING_ALPHA

        # Interpret the signals
        met_slo        = signal.latency_ms <= signal.latency_slo_ms
        cost_efficient = signal.cost_usd < 0.005  # cheap model proxy

        # ── Quality dimension ───────────────────────────────────────────────
        if signal.had_retry:
            # Retry happened → bump quality weight (pay for better model next time)
            delta_q = +0.05
        elif signal.success and not signal.had_retry:
            # Clean success → slight quality weight relief (cheaper models ok)
            delta_q = -0.01
        else:
            delta_q = 0.0

        # ── Latency dimension ───────────────────────────────────────────────
        if not met_slo:
            delta_l = +0.04   # SLO miss → prioritize latency
        else:
            delta_l = -0.01   # SLO met → slight latency weight relief

        # ── Cost dimension ─────────────────────────────────────────────────
        if cost_efficient and signal.success:
            delta_c = +0.02   # cheap model worked → reinforce cost priority
        else:
            delta_c = -0.01

        # ── Reliability dimension ──────────────────────────────────────────
        if not signal.success:
            delta_r = +0.04   # failure → prioritize reliability
        else:
            delta_r = -0.01

        # Apply EMA updates
        vec.cost_weight        = a * (vec.cost_weight + delta_c)        + (1 - a) * vec.cost_weight
        vec.latency_weight     = a * (vec.latency_weight + delta_l)     + (1 - a) * vec.latency_weight
        vec.quality_weight     = a * (vec.quality_weight + delta_q)     + (1 - a) * vec.quality_weight
        vec.reliability_weight = a * (vec.reliability_weight + delta_r) + (1 - a) * vec.reliability_weight

        # Periodic decay toward defaults (prevents runaway specialization)
        if vec.sample_count % DECAY_EVERY_N == 0:
            d = DECAY_ALPHA
            vec.cost_weight        = d * DEFAULT_COST_WEIGHT        + (1 - d) * vec.cost_weight
            vec.latency_weight     = d * DEFAULT_LATENCY_WEIGHT     + (1 - d) * vec.latency_weight
            vec.quality_weight     = d * DEFAULT_QUALITY_WEIGHT     + (1 - d) * vec.quality_weight
            vec.reliability_weight = d * DEFAULT_RELIABILITY_WEIGHT + (1 - d) * vec.reliability_weight
            logger.debug("runtime_learner.decay tenant=%s intent=%s", "...", "...")

        vec.normalize()

        logger.debug(
            "runtime_learner.update tenant=%s intent=%s samples=%d "
            "c=%.3f l=%.3f r=%.3f q=%.3f",
            "...", "...",
            vec.sample_count,
            vec.cost_weight, vec.latency_weight,
            vec.reliability_weight, vec.quality_weight,
        )


# ── Singleton ──────────────────────────────────────────────────────────────────
_learner: Optional[RuntimeLearner] = None
_learner_lock = threading.Lock()


def get_runtime_learner() -> RuntimeLearner:
    global _learner
    if _learner is None:
        with _learner_lock:
            if _learner is None:
                _learner = RuntimeLearner()
    return _learner
