"""
Dynamic Weighter — Adaptive Provider Weight Computation

Computes a composite routing weight [0.0, 1.0] for every provider × model
combination, updated every N seconds from live metrics.

Weight formula (configurable, default weights):
  W = w_cost    × cost_score(provider)        # 35% — lower cost = higher score
    + w_latency × latency_score(provider)     # 30% — lower p95 = higher score
    + w_reliability × reliability_score(p)   # 25% — success rate
    + w_quality × quality_score(provider)    # 10% — from benchmarks

Adaptive tuning:
  - If a provider's p95 latency jumps > 2× baseline → weight penalty
  - If error rate spikes > 5% over 5 min → weight penalty
  - If a provider has been circuit-open → weight = 0 (excluded from pool)
  - If cache hit rate for provider is high → slight weight boost (cache affinity)

Scores are normalised within the current available-provider pool so weights
always sum to 1.0 across enabled providers per tier.

Design: intentionally stateless compute. Weights are recalculated on demand
and cached in ProviderRegistry.routing_weight.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from services.routing.provider_registry import (
    ProviderSpec, ProviderRegistry, CircuitState, get_registry
)

logger = logging.getLogger(__name__)


# ── Weight configuration ───────────────────────────────────────────────────

@dataclass
class WeightConfig:
    cost_weight:        float = 0.35
    latency_weight:     float = 0.30
    reliability_weight: float = 0.25
    quality_weight:     float = 0.10

    # Penalty multipliers
    high_latency_penalty: float = 0.60   # if p95 > 2× tier median
    error_spike_penalty:  float = 0.50   # if error_rate > 5%
    cache_affinity_bonus: float = 1.10   # if provider has >20% cache rate

    # ── Evaluation-Driven Reinforcement bounds (Priority 3) ────────────────
    # quality_score = baseline × clamp(feedback_factor, reinforcement_min, reinforcement_max)
    reinforcement_min:  float = 0.70   # floor: cannot penalise quality below 70% of baseline
    reinforcement_max:  float = 1.30   # cap:   cannot boost quality above 130% of baseline
    # Minimum final_weight for any healthy eligible provider (preserves exploration)
    min_exploration_weight: float = 0.05
    # EMA smoothing alpha for weight changes (lower = slower adaptation, less oscillation)
    weight_ema_alpha: float = 0.20


DEFAULT_WEIGHT_CONFIG = WeightConfig()

# Stores the previous-iteration raw weights for EMA smoothing (per provider)
_prev_raw_weights: Dict[str, float] = {}


# ── Quality baseline (from benchmarks, periodically updated) ──────────────

# Higher = better quality. Based on MMLU/HumanEval/LMSYS Arena composite scores.
# Updated manually or via `ProviderBenchmarker` async job.
PROVIDER_QUALITY_BASELINE: Dict[str, float] = {
    "openai":    0.95,
    "anthropic": 0.97,
    "gemini":    0.90,
    "groq":      0.78,     # fast but smaller models
    "minimax":   0.72,
}


@dataclass
class WeightedProvider:
    provider_id: str
    model_id:    str
    tier:        str
    raw_weight:  float      # before normalisation
    final_weight: float     # normalised [0, 1]
    cost_score:       float
    latency_score:    float
    reliability_score: float
    quality_score:    float
    is_eligible:      bool  # False if circuit open or disabled


class DynamicWeighter:
    """
    Computes adaptive routing weights for all provider × model combinations.
    Called by the routing engine before each provider selection.
    """

    def __init__(self, config: WeightConfig = DEFAULT_WEIGHT_CONFIG) -> None:
        self._config = config

    def compute_weights(
        self,
        tier: str,
        registry: Optional[ProviderRegistry] = None,
        cache_hit_rates: Optional[Dict[str, float]] = None,
        intent_class: Optional[str] = None,   # P10: PromptIntent.value string
    ) -> List[WeightedProvider]:
        """
        Compute normalised routing weights for all providers eligible for `tier`.

        Parameters
        ----------
        tier             cheap | mid | high
        registry         ProviderRegistry (uses singleton if None)
        cache_hit_rates  Optional dict {provider_id -> cache_hit_rate 0..1}
                         Used for cache affinity bonus.
        intent_class     Optional PromptIntent value string for specialisation bias.

        Returns list sorted descending by final_weight.
        """
        if registry is None:
            registry = get_registry()
        cache_hit_rates = cache_hit_rates or {}

        # Gather all eligible providers for this tier
        all_providers = registry.all_providers()
        candidates: List[Tuple[ProviderSpec, str]] = []  # (spec, model_id)
        for spec in all_providers:
            for model_id, model in spec.models.items():
                if model.tier == tier:
                    candidates.append((spec, model_id))

        if not candidates:
            logger.warning("no providers found for tier=%s", tier)
            return []

        # Compute raw scores for all candidates
        weighted = []
        costs    = [spec.models[mid].input_cost_per_1m for spec, mid in candidates]
        latencies = [spec.latency.p95_ms for spec, mid in candidates]

        cost_min   = min(costs)    if costs    else 1
        lat_min    = min(latencies) if latencies else 1

        for (spec, model_id) in candidates:
            model   = spec.models[model_id]
            eligible = spec.is_available()

            # ── Cost score: inverse normalised by cheapest in pool ─────
            # Bounded [0.1, 1.0] to avoid penalising expensive models too harshly
            cost_ratio   = cost_min / max(model.input_cost_per_1m, 1e-9)
            cost_score   = min(1.0, max(0.1, cost_ratio))

            # ── Latency score: inverse normalised by fastest in pool ───
            lat_ratio    = lat_min / max(spec.latency.p95_ms, 1)
            latency_score = min(1.0, max(0.1, lat_ratio))

            # ── Reliability score: directly from success_rate ──────────
            reliability_score = spec.reliability.success_rate

            # ── Quality score: evaluation-driven reinforcement (bounded) ──
            from services.routing.evaluation_layer import get_evaluation_layer
            eval_layer = get_evaluation_layer()
            base_quality = PROVIDER_QUALITY_BASELINE.get(spec.provider_id, 0.75)
            raw_eval_score = eval_layer.get_provider_quality_sync(spec.provider_id, base_quality)
            # Compute feedback factor relative to the baseline, then clamp to [min, max]
            if base_quality > 0:
                feedback_factor = raw_eval_score / base_quality
            else:
                feedback_factor = 1.0
            feedback_factor = max(
                self._config.reinforcement_min,
                min(self._config.reinforcement_max, feedback_factor),
            )
            quality_score = base_quality * feedback_factor

            # ── Margin score: from RealtimeProfitabilityEngine ─────────
            from services.routing.profitability_engine import get_profitability_engine
            prof_engine = get_profitability_engine()
            margin = prof_engine.get_provider_margin_sync(spec.provider_id)
            margin_score = max(0.01, margin)

            # Multiplicative utility model
            raw = quality_score * latency_score * reliability_score * margin_score

            # Apply penalties
            if spec.latency.p95_ms > 2 * latencies[0]:  # > 2× fastest
                raw *= self._config.high_latency_penalty

            if spec.reliability.success_rate < 0.95:
                error_rate = 1 - spec.reliability.success_rate
                if error_rate > 0.05:
                    raw *= self._config.error_spike_penalty

            # Cache affinity bonus
            cache_rate = cache_hit_rates.get(spec.provider_id, 0.0)
            if cache_rate > 0.20:
                raw *= self._config.cache_affinity_bonus

            # ── P10: Provider Specialization Bias ────────────────────────
            if intent_class:
                try:
                    from services.routing.prompt_intent import PromptIntent, get_specialization_bias
                    intent = PromptIntent(intent_class)
                    bias = get_specialization_bias(spec.provider_id, intent)
                    raw *= bias
                except (ValueError, Exception):
                    pass  # unknown intent — no bias applied

            # Circuit open → zero weight
            if not eligible:
                raw = 0.0
                smoothed_raw = 0.0  # Skip EMA for ineligible providers
            else:
                # ── EMA smoothing: blend with previous raw weight to damp oscillation ──
                prev_raw = _prev_raw_weights.get(f"{spec.provider_id}:{model_id}", raw)
                alpha = self._config.weight_ema_alpha
                smoothed_raw = alpha * raw + (1.0 - alpha) * prev_raw
                _prev_raw_weights[f"{spec.provider_id}:{model_id}"] = smoothed_raw

            weighted.append(WeightedProvider(
                provider_id=spec.provider_id,
                model_id=model_id,
                tier=tier,
                raw_weight=round(smoothed_raw, 6),
                final_weight=0.0,        # set during normalisation
                cost_score=round(cost_score, 4),
                latency_score=round(latency_score, 4),
                reliability_score=round(reliability_score, 4),
                quality_score=round(quality_score, 4),
                is_eligible=eligible,
            ))

        # Normalise weights so they sum to 1.0 across eligible candidates
        total_raw = sum(w.raw_weight for w in weighted)
        if total_raw > 0:
            for w in weighted:
                w.final_weight = round(w.raw_weight / total_raw, 6)
        else:
            # Fallback: equal weights for eligible candidates
            eligible_count = sum(1 for w in weighted if w.is_eligible)
            for w in weighted:
                w.final_weight = 1.0 / eligible_count if w.is_eligible and eligible_count > 0 else 0.0

        # ── Minimum exploration weight: ensure no healthy provider is starved ──
        min_w = self._config.min_exploration_weight
        eligible_count = sum(1 for w in weighted if w.is_eligible)
        if eligible_count > 1:
            needs_boost = [w for w in weighted if w.is_eligible and w.final_weight < min_w]
            if needs_boost:
                boost_total = sum(min_w - w.final_weight for w in needs_boost)
                boosted_ids = {w.provider_id for w in needs_boost}
                for w in needs_boost:
                    w.final_weight = min_w
                # Drain the boost evenly from providers above min_w
                donors = [w for w in weighted if w.is_eligible and w.provider_id not in boosted_ids and w.final_weight > min_w]
                if donors:
                    drain_per_donor = boost_total / len(donors)
                    for d in donors:
                        d.final_weight = max(min_w, round(d.final_weight - drain_per_donor, 6))

        # Update registry with computed weights
        for w in weighted:
            spec = registry.get(w.provider_id)
            if spec:
                spec.routing_weight = w.final_weight

        # Sort by final_weight descending
        weighted.sort(key=lambda w: -w.final_weight)

        logger.debug(
            "weights_computed tier=%s top=%s/%s weight=%.4f",
            tier,
            weighted[0].provider_id if weighted else "none",
            weighted[0].model_id if weighted else "none",
            weighted[0].final_weight if weighted else 0,
        )
        return weighted

    def select_provider(
        self,
        tier: str,
        weighted: Optional[List[WeightedProvider]] = None,
        strategy: str = "weighted_random",
        exclude_providers: Optional[set] = None,
    ) -> Optional[WeightedProvider]:
        """
        Select a provider using the configured strategy.

        Strategies:
          weighted_random  - sample proportional to weight (default)
          top_k            - always pick the highest weight
          round_robin      - sequential (useful for A/B testing)
        """
        import random

        if weighted is None:
            weighted = self.compute_weights(tier)

        exclude = exclude_providers or set()
        eligible = [w for w in weighted if w.is_eligible and w.provider_id not in exclude]
        if not eligible:
            return None

        if strategy == "top_k":
            return eligible[0]

        if strategy == "weighted_random":
            total = sum(w.final_weight for w in eligible)
            if total <= 0:
                return eligible[0]
            r = random.uniform(0, total)
            cumulative = 0.0
            for w in eligible:
                cumulative += w.final_weight
                if r <= cumulative:
                    return w
            return eligible[-1]

        # round_robin fallback: just pick first (caller should rotate)
        return eligible[0]

    def compute_latency_score(
        self, provider_id: str, tier: str, slo_p95_ms: float = 2000
    ) -> float:
        """
        Score this provider's latency against the tier SLO.
        Returns 1.0 (perfect) to 0.0 (completely misses SLO).
        """
        registry = get_registry()
        spec = registry.get(provider_id)
        if not spec:
            return 0.0
        ratio = slo_p95_ms / max(spec.latency.p95_ms, 1)
        return round(min(1.0, ratio), 4)


# ── Singleton ─────────────────────────────────────────────────────────────
_weighter: Optional[DynamicWeighter] = None


def get_weighter(config: Optional[WeightConfig] = None) -> DynamicWeighter:
    global _weighter
    if _weighter is None:
        _weighter = DynamicWeighter(config or DEFAULT_WEIGHT_CONFIG)
    return _weighter
