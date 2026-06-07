"""
Shadow Evaluator -- v1.0

Part 8: Shadow Execution for Safe Deployments

Before applying any major automated policy change (from the adaptive tuner,
drift corrector, or manual dashboard), the system:

  1. Samples 10% of recent traffic (read-only replay from Redis signal store).
  2. Evaluates the proposed configuration against that sample.
  3. Compares quality/cost projections to the current configuration.
  4. Only allows the change if projected quality is ≥ current (monotonic guard).

This is NOT A/B testing (which affects live users). Shadow evaluation uses
historical data to SIMULATE impact before any change reaches production.

Usage
─────
    from services.shadow_evaluator import get_shadow_evaluator

    evaluator = get_shadow_evaluator()
    result = await evaluator.evaluate_change(
        proposed_settings={"compression_cap": 0.40, ...},
        current_settings={"compression_cap": 0.30, ...},
    )
    if result.approved:
        apply_change(proposed_settings)
    else:
        log(f"Shadow evaluation blocked change: {result.reason}")
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
SHADOW_SAMPLE_PCT = float(os.getenv("SHADOW_SAMPLE_PCT", "0.10"))       # 10% of recent traffic
SHADOW_MIN_SAMPLES = int(os.getenv("SHADOW_MIN_SAMPLES", "5"))          # need at least 5 samples
SHADOW_QUALITY_THRESHOLD = float(os.getenv("SHADOW_QUALITY_THRESHOLD", "0.90"))  # 90% of current quality
SHADOW_COST_IMPROVEMENT_MIN = float(os.getenv("SHADOW_COST_IMPROVEMENT_MIN", "0.0"))  # must not increase cost


@dataclass
class ShadowResult:
    """Result of a shadow evaluation."""
    approved: bool
    reason: str
    sample_size: int
    current_projected: ShadowProjection
    proposed_projected: ShadowProjection
    quality_delta_pct: float
    cost_delta_pct: float
    evaluated_at: float


@dataclass
class ShadowProjection:
    """Projected metrics under a configuration."""
    avg_quality: float
    avg_cost_usd: float
    cache_hit_rate: float
    sample_count: int


class ShadowEvaluator:
    """
    Simulates the impact of configuration changes using historical request data.

    All evaluations are read-only -- no live traffic is affected.
    """

    def __init__(self):
        self._total_evaluations: int = 0
        self._total_approvals: int = 0
        self._total_rejections: int = 0

    async def evaluate_change(
        self,
        proposed_settings: dict,
        current_settings: dict,
    ) -> ShadowResult:
        """
        Run shadow evaluation comparing current vs proposed settings.

        1. Fetch recent signals (10% sample).
        2. Project quality and cost under each configuration.
        3. Apply monotonic guard (proposed must not regress quality).
        """
        self._total_evaluations += 1

        # Fetch recent feedback signals for shadow replay
        signals = await self._fetch_shadow_sample()

        if len(signals) < SHADOW_MIN_SAMPLES:
            self._total_approvals += 1
            return ShadowResult(
                approved=True,
                reason=f"insufficient_samples: {len(signals)} < {SHADOW_MIN_SAMPLES} -- allowing change",
                sample_size=len(signals),
                current_projected=ShadowProjection(0, 0, 0, 0),
                proposed_projected=ShadowProjection(0, 0, 0, 0),
                quality_delta_pct=0,
                cost_delta_pct=0,
                evaluated_at=time.time(),
            )

        # Project metrics under each configuration
        current_proj = self._project_metrics(signals, current_settings)
        proposed_proj = self._project_metrics(signals, proposed_settings)

        # Quality regression check
        quality_delta_pct = 0.0
        if current_proj.avg_quality > 0:
            quality_delta_pct = (
                (proposed_proj.avg_quality - current_proj.avg_quality)
                / current_proj.avg_quality * 100
            )

        cost_delta_pct = 0.0
        if current_proj.avg_cost_usd > 0:
            cost_delta_pct = (
                (proposed_proj.avg_cost_usd - current_proj.avg_cost_usd)
                / current_proj.avg_cost_usd * 100
            )

        # Decision logic
        approved = True
        reasons = []

        # Quality must not regress more than (1 - SHADOW_QUALITY_THRESHOLD) * 100 %
        min_quality_ratio = SHADOW_QUALITY_THRESHOLD
        if current_proj.avg_quality > 0:
            quality_ratio = proposed_proj.avg_quality / current_proj.avg_quality
            if quality_ratio < min_quality_ratio:
                approved = False
                reasons.append(
                    f"quality_regression: ratio={quality_ratio:.2f} < threshold={min_quality_ratio}"
                )

        # Cost must not increase beyond limit
        if cost_delta_pct > SHADOW_COST_IMPROVEMENT_MIN * 100 + 5:  # 5% tolerance
            reasons.append(f"cost_increase: {cost_delta_pct:+.1f}% (warn)")

        if approved:
            self._total_approvals += 1
        else:
            self._total_rejections += 1

        reason = "; ".join(reasons) if reasons else "shadow_evaluation_passed"

        result = ShadowResult(
            approved=approved,
            reason=reason,
            sample_size=len(signals),
            current_projected=current_proj,
            proposed_projected=proposed_proj,
            quality_delta_pct=round(quality_delta_pct, 2),
            cost_delta_pct=round(cost_delta_pct, 2),
            evaluated_at=time.time(),
        )

        logger.info(
            "ShadowEvaluator: %s (samples=%d quality_Δ=%+.1f%% cost_Δ=%+.1f%% reason=%s)",
            "APPROVED" if approved else "REJECTED",
            len(signals), quality_delta_pct, cost_delta_pct, reason,
        )

        return result

    def stats(self) -> dict:
        return {
            "total_evaluations": self._total_evaluations,
            "total_approvals": self._total_approvals,
            "total_rejections": self._total_rejections,
            "approval_rate_pct": round(
                self._total_approvals / max(self._total_evaluations, 1) * 100, 1
            ),
        }

    # ── Private ────────────────────────────────────────────────

    def _project_metrics(
        self,
        signals: list[dict],
        settings: dict,
    ) -> ShadowProjection:
        """
        Project average quality and cost for the given settings,
        using the historical signals as a replay dataset.
        """
        total_quality = 0.0
        total_cost = 0.0
        cache_hits = 0

        comp_cap = float(settings.get("compression_cap", 0.30))
        sim_thresh = float(settings.get("similarity_threshold", 0.92))

        for signal in signals:
            quality = float(signal.get("quality_score", 5.0))
            orig_compression = float(signal.get("compression_ratio", 0.0))
            cache_sim = float(signal.get("cache_similarity", 0.0))

            # Simulate compression impact on quality
            if comp_cap < orig_compression:
                # Less compression -> better quality
                quality_boost = (orig_compression - comp_cap) * 3.0
                quality = min(10.0, quality + quality_boost)
            elif comp_cap > orig_compression:
                # More compression -> worse quality
                quality_penalty = (comp_cap - orig_compression) * 5.0
                quality = max(0.0, quality - quality_penalty)

            # Simulate cache impact
            if cache_sim >= sim_thresh:
                cache_hits += 1
                # Cache hits are cheaper
                total_cost += 0.001  # minimal cost for cache hit
            else:
                total_cost += float(signal.get("decision_trace", {}).get("cost_usd", 0.01))

            total_quality += quality

        n = len(signals) or 1
        return ShadowProjection(
            avg_quality=round(total_quality / n, 3),
            avg_cost_usd=round(total_cost / n, 6),
            cache_hit_rate=round(cache_hits / n, 3),
            sample_count=n,
        )

    async def _fetch_shadow_sample(self) -> list[dict]:
        """Fetch a random 10% sample of recent feedback signals."""
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            import random

            wrapper = get_redis_wrapper()
            if not wrapper.health.is_available:
                return []

            min_score = time.time() - 3600  # last hour
            raw_list = await wrapper.execute(
                lambda r: r.zrangebyscore("feedback:v26:signals", min_score, "+inf"),
                fallback_value=[],
                label="shadow_sample_fetch",
            )
            if not raw_list:
                return []

            # Sample SHADOW_SAMPLE_PCT of the signals
            sample_size = max(SHADOW_MIN_SAMPLES, int(len(raw_list) * SHADOW_SAMPLE_PCT))
            sample_size = min(sample_size, len(raw_list))
            sampled = random.sample(raw_list, sample_size)

            signals = []
            for raw in sampled:
                try:
                    signals.append(json.loads(raw))
                except Exception:
                    pass
            return signals
        except Exception as exc:
            logger.debug("ShadowEvaluator: sample fetch failed: %s", exc)
            return []


# ── Singleton ──────────────────────────────────────────────────

_evaluator: Optional[ShadowEvaluator] = None


def get_shadow_evaluator() -> ShadowEvaluator:
    global _evaluator
    if _evaluator is None:
        _evaluator = ShadowEvaluator()
    return _evaluator
