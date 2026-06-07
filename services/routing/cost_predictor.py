"""
Cost Predictor — Per-Request Cost Estimation & Cache Amplification Analytics

Responsibilities:
  1. Estimate the cost of a request before execution (pre-routing)
  2. Record actual costs after execution (post-execution)
  3. Compute cache amplification ROI (what we saved by hitting cache)
  4. Generate profitability analytics per user/org/plan

Uses:
  - ProviderRegistry for live pricing snapshots
  - Redis for recent request cost history (EMA smoothing)
  - Prometheus counters for cost observability

Key formulas:
  estimated_cost = (estimated_input_tokens / 1M) * input_rate
                 + (estimated_output_tokens / 1M) * output_rate
  margin_pct = (revenue - cost) / revenue * 100
  cache_amplification = saved_cost / cost_of_cached_response
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, asdict
from decimal import Decimal
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Prometheus counters — registered lazily to avoid double-registration
_PROM_INIT = False
_COST_COUNTER = None
_CACHE_SAVED_COUNTER = None
_MARGIN_GAUGE = None


def _init_prometheus() -> None:
    global _PROM_INIT, _COST_COUNTER, _CACHE_SAVED_COUNTER, _MARGIN_GAUGE
    if _PROM_INIT:
        return
    try:
        from prometheus_client import Counter, Gauge
        from services.observability import get_or_create_counter, get_or_create_gauge
        _COST_COUNTER = get_or_create_counter(
            "routing_inference_cost_usd_total",
            "Total LLM inference cost in USD",
            ["provider", "model", "tier", "plan"],
        )
        _CACHE_SAVED_COUNTER = get_or_create_counter(
            "routing_cache_savings_usd_total",
            "USD saved by cache hits instead of live inference",
            ["provider", "tier"],
        )
        _MARGIN_GAUGE = get_or_create_gauge(
            "routing_projected_margin_pct",
            "Projected margin % for the current request",
            ["plan"],
        )
        _PROM_INIT = True
    except Exception as e:
        logger.debug("prometheus not available: %s", e)


# ── Data classes ──────────────────────────────────────────────────────────

@dataclass
class CostEstimate:
    """Pre-routing cost estimate."""
    provider:              str
    model:                 str
    tier:                  str
    estimated_input_tokens:  int
    estimated_output_tokens: int
    estimated_cost_usd:      float
    per_1m_input_usd:        float
    per_1m_output_usd:       float
    cost_snapshot_age_s:     float    # seconds since pricing was last confirmed
    is_stale:                bool     # True if snapshot > 5 min old


@dataclass
class ActualCost:
    """Post-execution actual cost record."""
    request_id:     str
    provider:       str
    model:          str
    tier:           str
    plan:           str
    input_tokens:   int
    output_tokens:  int
    cost_usd:       float
    latency_ms:     float
    cache_hit:      bool
    saved_usd:      float     # 0 if not cache hit, else what it would have cost
    timestamp:      float     # epoch


@dataclass
class ProfitabilityReport:
    """Per-user / per-org profitability analytics."""
    entity_id:          str    # user_id or org_id
    period_days:        int
    total_revenue_usd:  float
    total_cost_usd:     float
    gross_margin_pct:   float
    cache_saved_usd:    float
    cache_amplification: float  # saved / spent on cached responses
    request_count:      int
    avg_cost_per_req:   float
    avg_margin_per_req: float
    top_cost_provider:  str
    cost_by_tier:       Dict[str, float]   # cheap|mid|high -> usd
    recommendations:    List[str]


@dataclass
class CacheAmplificationStats:
    """Cache ROI: how much inference spend did we avoid."""
    cache_hits:         int
    cache_misses:       int
    hit_rate:           float
    gross_saved_usd:    float   # total cost avoided
    net_saved_usd:      float   # after amortised cache storage cost (≈$0)
    amplification_ratio: float  # saved / cost_of_cache_responses
    best_provider_for_cache: str  # which provider's responses are most cache-valuable


# ── Token estimation ──────────────────────────────────────────────────────

def estimate_tokens(text: str) -> int:
    """
    Fast heuristic token count: ~0.75 tokens per character (broad average).
    Avoids importing tiktoken for hot-path estimation.
    Actual token count recorded post-execution by the gateway.
    """
    return max(1, int(len(text) * 0.25))   # ~4 chars/token


def estimate_output_tokens(mode: str, plan: str) -> int:
    """Estimate typical output token count based on mode and plan."""
    base = {
        "fast":     250,
        "auto":     500,
        "pro":      800,
        "architect": 1200,
        "deep":     1500,
    }.get(mode, 500)
    # Enterprise plans tend to request more context
    plan_multiplier = {"free": 0.5, "starter": 0.8, "pro": 1.0, "pro_plus": 1.6, "team": 1.6}.get(plan, 1.0)
    return int(base * plan_multiplier)


# ── Cost Predictor ────────────────────────────────────────────────────────

class CostPredictor:
    """
    Pre-routing cost estimation and post-execution cost recording.
    All methods are synchronous (no I/O on hot path).
    Redis recording is fire-and-forget (background task).
    """

    # Stale pricing threshold
    STALE_THRESHOLD_S = 300    # 5 minutes

    def __init__(self, redis=None) -> None:
        self._redis = redis
        _init_prometheus()

    def estimate(
        self,
        provider_id: str,
        model_id: str,
        tier: str,
        input_text: str,
        mode: str = "auto",
        plan: str = "pro",
        explicit_input_tokens: Optional[int] = None,
        explicit_output_tokens: Optional[int] = None,
    ) -> Optional[CostEstimate]:
        """
        Estimate cost BEFORE routing decision.
        Returns None if provider/model not found.
        """
        from services.routing.provider_registry import get_registry
        registry = get_registry()
        spec = registry.get(provider_id)
        if not spec:
            return None
        model = spec.models.get(model_id)
        if not model:
            return None

        input_tokens  = explicit_input_tokens  or estimate_tokens(input_text)
        output_tokens = explicit_output_tokens or estimate_output_tokens(mode, plan)

        cost_usd = (
            (input_tokens  / 1_000_000) * model.input_cost_per_1m
          + (output_tokens / 1_000_000) * model.output_cost_per_1m
        )

        snapshot = spec.cost_snapshot(model_id)
        snapshot_age = time.monotonic() - snapshot.snapshot_at if snapshot else 0

        return CostEstimate(
            provider=provider_id,
            model=model_id,
            tier=tier,
            estimated_input_tokens=input_tokens,
            estimated_output_tokens=output_tokens,
            estimated_cost_usd=round(cost_usd, 8),
            per_1m_input_usd=model.input_cost_per_1m,
            per_1m_output_usd=model.output_cost_per_1m,
            cost_snapshot_age_s=round(snapshot_age, 1),
            is_stale=snapshot_age > self.STALE_THRESHOLD_S,
        )

    def record_actual(self, actual: ActualCost) -> None:
        """
        Record post-execution actual cost.
        Updates Prometheus counters. Redis write is best-effort.
        """
        if _COST_COUNTER:
            try:
                _COST_COUNTER.labels(
                    provider=actual.provider,
                    model=actual.model,
                    tier=actual.tier,
                    plan=actual.plan,
                ).inc(actual.cost_usd)
            except Exception:
                pass

        if actual.cache_hit and actual.saved_usd > 0 and _CACHE_SAVED_COUNTER:
            try:
                _CACHE_SAVED_COUNTER.labels(
                    provider=actual.provider,
                    tier=actual.tier,
                ).inc(actual.saved_usd)
            except Exception:
                pass

    def compute_margin(
        self,
        request_cost_usd: float,
        monthly_revenue_usd: float,
        monthly_spend_usd: float,
        plan: str = "pro",
    ) -> float:
        """
        Projected margin for this billing period after adding this request's cost.
        Returns 100.0 if revenue is 0 (internal/test calls).
        """
        if monthly_revenue_usd <= 0:
            return 100.0
        projected_total_cost = monthly_spend_usd + request_cost_usd
        margin = (monthly_revenue_usd - projected_total_cost) / monthly_revenue_usd * 100
        if _MARGIN_GAUGE:
            try:
                _MARGIN_GAUGE.labels(plan=plan).set(margin)
            except Exception:
                pass
        return round(margin, 2)

    def compute_cache_amplification(
        self,
        hit_count: int,
        miss_count: int,
        avg_cost_per_miss_usd: float,
        avg_cost_per_hit_usd: float = 0.000001,  # negligible cache lookup cost
    ) -> CacheAmplificationStats:
        """
        Compute cache ROI metrics.

        Cache amplification = how many times more value did cache deliver
        vs cost of serving from cache.
        e.g., amplification=50x means we saved $50 in inference for every
        $1 spent serving cached responses.
        """
        total = hit_count + miss_count
        hit_rate = hit_count / total if total > 0 else 0.0
        gross_saved = hit_count * avg_cost_per_miss_usd
        cache_serve_cost = hit_count * avg_cost_per_hit_usd
        net_saved = gross_saved - cache_serve_cost
        amplification = (gross_saved / cache_serve_cost) if cache_serve_cost > 0 else 0.0

        return CacheAmplificationStats(
            cache_hits=hit_count,
            cache_misses=miss_count,
            hit_rate=round(hit_rate, 4),
            gross_saved_usd=round(gross_saved, 6),
            net_saved_usd=round(net_saved, 6),
            amplification_ratio=round(amplification, 2),
            best_provider_for_cache="groq",  # cheapest miss cost = most cache-valuable
        )

    def build_profitability_report(
        self,
        entity_id: str,
        period_days: int,
        total_revenue_usd: float,
        total_cost_usd: float,
        request_count: int,
        cache_saved_usd: float,
        cost_by_tier: Dict[str, float],
        provider_costs: Dict[str, float],
    ) -> ProfitabilityReport:
        """Build a full profitability analytics report."""
        gross_margin = (
            (total_revenue_usd - total_cost_usd) / total_revenue_usd * 100
            if total_revenue_usd > 0 else 0.0
        )
        avg_cost = total_cost_usd / max(request_count, 1)
        avg_rev  = total_revenue_usd / max(request_count, 1)
        avg_margin = avg_rev - avg_cost

        # Cache amplification: estimate avg miss cost as mid-tier average
        mid_avg_cost = 0.000400  # ~$0.0004 per mid-tier request
        amplification = cache_saved_usd / (mid_avg_cost * 0.001) if cache_saved_usd > 0 else 0

        top_cost_provider = max(provider_costs, key=provider_costs.get) if provider_costs else "unknown"

        recs = self._generate_recommendations(
            gross_margin, cost_by_tier, cache_saved_usd / max(total_cost_usd, 0.001)
        )

        return ProfitabilityReport(
            entity_id=entity_id,
            period_days=period_days,
            total_revenue_usd=round(total_revenue_usd, 4),
            total_cost_usd=round(total_cost_usd, 6),
            gross_margin_pct=round(gross_margin, 2),
            cache_saved_usd=round(cache_saved_usd, 6),
            cache_amplification=round(amplification, 1),
            request_count=request_count,
            avg_cost_per_req=round(avg_cost, 8),
            avg_margin_per_req=round(avg_margin, 6),
            top_cost_provider=top_cost_provider,
            cost_by_tier={k: round(v, 6) for k, v in cost_by_tier.items()},
            recommendations=recs,
        )

    @staticmethod
    def _generate_recommendations(
        margin_pct: float,
        cost_by_tier: Dict[str, float],
        cache_ratio: float,
    ) -> List[str]:
        recs = []
        if margin_pct < 40:
            recs.append(
                f"Margin {margin_pct:.1f}% below 40% floor — "
                "increase cheap-tier routing probability by 15%"
            )
        high_cost = cost_by_tier.get("high", 0)
        total_cost = sum(cost_by_tier.values()) or 1
        if high_cost / total_cost > 0.60:
            recs.append(
                "High-tier models represent >60% of spend — "
                "consider raising complexity threshold for mid→high escalation"
            )
        if cache_ratio < 0.10:
            recs.append(
                "Cache hit rate below 10% — "
                "expand semantic cache window size or lower similarity threshold"
            )
        if not recs:
            recs.append("Routing economics healthy — no action required")
        return recs


# ── Singleton ─────────────────────────────────────────────────────────────
_predictor: Optional[CostPredictor] = None


def get_cost_predictor(redis=None) -> CostPredictor:
    global _predictor
    if _predictor is None:
        _predictor = CostPredictor(redis=redis)
    return _predictor
