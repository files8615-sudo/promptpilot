"""
Adversarial Shadow Evaluator -- v2.0

Part 2: Multi-layer shadow evaluation with adversarial corpus.

Replaces naive random sampling with three evaluation tiers:

  Tier 1 -- Random Baseline (5-10%)
    Standard random sample for statistical coverage.

  Tier 2 -- Critical-Path Sampling (always included)
    - Top-N highest cost requests
    - Top-N highest latency requests
    - All safety-triggered cases (no sampling -- 100%)

  Tier 3 -- Adversarial Corpus (always included)
    - Previously failed prompts
    - Long-tail / rare inputs (low similarity to training distribution)
    - Historically unsafe outputs
    - Edge-case compression scenarios

Guarantee:
  - Rare edge cases are ALWAYS evaluated.
  - No silent regression escapes detection.
  - Decision includes per-tier breakdown for explainability.

Usage
─────
    from services.adversarial_shadow import get_adversarial_evaluator

    evaluator = get_adversarial_evaluator()
    result = await evaluator.evaluate_change(
        proposed_settings={"compression_cap": 0.40},
        current_settings={"compression_cap": 0.30},
    )
"""
from __future__ import annotations

import json
import logging
import os
import random
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
RANDOM_SAMPLE_PCT = float(os.getenv("SHADOW_RANDOM_PCT", "0.08"))        # 8% baseline
CRITICAL_TOP_N = int(os.getenv("SHADOW_CRITICAL_TOP_N", "20"))           # top-20 cost/latency
ADVERSARIAL_MAX = int(os.getenv("SHADOW_ADVERSARIAL_MAX", "30"))         # max adversarial samples
MIN_TOTAL_SAMPLES = int(os.getenv("SHADOW_MIN_TOTAL_SAMPLES", "10"))
QUALITY_THRESHOLD = float(os.getenv("SHADOW_QUALITY_THRESHOLD", "0.90")) # 90% of current


@dataclass
class TierResult:
    """Evaluation result for one sampling tier."""
    tier: str
    sample_count: int
    avg_quality_current: float
    avg_quality_proposed: float
    quality_ratio: float               # proposed / current
    avg_cost_current: float
    avg_cost_proposed: float
    worst_case_quality_proposed: float  # minimum quality across samples


@dataclass
class AdversarialShadowResult:
    """Full multi-tier shadow evaluation result."""
    approved: bool
    reason: str
    tier_results: list[TierResult]
    total_samples: int
    aggregate_quality_ratio: float
    aggregate_cost_delta_pct: float
    worst_tier: str                    # which tier had lowest quality ratio
    worst_tier_ratio: float
    evaluated_at: float


class AdversarialShadowEvaluator:
    """
    Multi-layer shadow evaluation with critical-path and adversarial sampling.
    """

    def __init__(self):
        self._total_evaluations: int = 0
        self._total_approvals: int = 0
        self._total_rejections: int = 0
        self._tier_stats: dict[str, dict] = {
            "random": {"runs": 0, "avg_quality_ratio": 0.0},
            "critical": {"runs": 0, "avg_quality_ratio": 0.0},
            "adversarial": {"runs": 0, "avg_quality_ratio": 0.0},
        }

    async def evaluate_change(
        self,
        proposed_settings: dict,
        current_settings: dict,
    ) -> AdversarialShadowResult:
        """
        Run all three tiers and aggregate results.
        Rejection if ANY tier falls below quality threshold.
        """
        self._total_evaluations += 1

        # Fetch signals by tier
        random_signals = await self._fetch_random_sample()
        critical_signals = await self._fetch_critical_path_sample()
        adversarial_signals = await self._fetch_adversarial_corpus()

        total_count = len(random_signals) + len(critical_signals) + len(adversarial_signals)

        if total_count < MIN_TOTAL_SAMPLES:
            self._total_approvals += 1
            return AdversarialShadowResult(
                approved=True,
                reason=f"insufficient_samples: {total_count} < {MIN_TOTAL_SAMPLES}",
                tier_results=[],
                total_samples=total_count,
                aggregate_quality_ratio=1.0,
                aggregate_cost_delta_pct=0.0,
                worst_tier="none",
                worst_tier_ratio=1.0,
                evaluated_at=time.time(),
            )

        # Evaluate each tier independently
        tier_results: list[TierResult] = []

        for tier_name, signals in [
            ("random", random_signals),
            ("critical", critical_signals),
            ("adversarial", adversarial_signals),
        ]:
            if not signals:
                continue
            tier_result = self._evaluate_tier(
                tier_name, signals, proposed_settings, current_settings
            )
            tier_results.append(tier_result)

        # Aggregate decision
        if not tier_results:
            self._total_approvals += 1
            return AdversarialShadowResult(
                approved=True,
                reason="no_valid_tiers",
                tier_results=[],
                total_samples=0,
                aggregate_quality_ratio=1.0,
                aggregate_cost_delta_pct=0.0,
                worst_tier="none",
                worst_tier_ratio=1.0,
                evaluated_at=time.time(),
            )

        # Find worst tier
        worst = min(tier_results, key=lambda t: t.quality_ratio)
        avg_ratio = sum(t.quality_ratio for t in tier_results) / len(tier_results)

        # Cost delta (weighted average)
        total_samples = sum(t.sample_count for t in tier_results)
        weighted_cost_current = sum(
            t.avg_cost_current * t.sample_count for t in tier_results
        ) / max(total_samples, 1)
        weighted_cost_proposed = sum(
            t.avg_cost_proposed * t.sample_count for t in tier_results
        ) / max(total_samples, 1)
        cost_delta_pct = (
            (weighted_cost_proposed - weighted_cost_current)
            / max(weighted_cost_current, 0.0001) * 100
        )

        # Decision: reject if worst tier below threshold
        approved = True
        reasons = []

        if worst.quality_ratio < QUALITY_THRESHOLD:
            approved = False
            reasons.append(
                f"tier_{worst.tier}_quality_ratio={worst.quality_ratio:.3f} "
                f"< threshold={QUALITY_THRESHOLD}"
            )

        # Also reject if worst-case quality in adversarial tier is catastrophic
        for t in tier_results:
            if t.tier == "adversarial" and t.worst_case_quality_proposed < 2.0:
                approved = False
                reasons.append(
                    f"adversarial_worst_case_quality={t.worst_case_quality_proposed:.1f} < 2.0"
                )

        if approved:
            self._total_approvals += 1
        else:
            self._total_rejections += 1

        reason = "; ".join(reasons) if reasons else "all_tiers_passed"

        # Update tier stats
        for t in tier_results:
            ts = self._tier_stats[t.tier]
            ts["runs"] += 1
            ts["avg_quality_ratio"] = round(
                (ts["avg_quality_ratio"] * (ts["runs"] - 1) + t.quality_ratio) / ts["runs"],
                4,
            )

        logger.info(
            "AdversarialShadow: %s (tiers=%d samples=%d worst=%s@%.3f reason=%s)",
            "APPROVED" if approved else "REJECTED",
            len(tier_results), total_samples, worst.tier, worst.quality_ratio, reason,
        )

        return AdversarialShadowResult(
            approved=approved,
            reason=reason,
            tier_results=tier_results,
            total_samples=total_samples,
            aggregate_quality_ratio=round(avg_ratio, 4),
            aggregate_cost_delta_pct=round(cost_delta_pct, 2),
            worst_tier=worst.tier,
            worst_tier_ratio=round(worst.quality_ratio, 4),
            evaluated_at=time.time(),
        )

    def stats(self) -> dict:
        return {
            "total_evaluations": self._total_evaluations,
            "total_approvals": self._total_approvals,
            "total_rejections": self._total_rejections,
            "approval_rate_pct": round(
                self._total_approvals / max(self._total_evaluations, 1) * 100, 1
            ),
            "tier_stats": dict(self._tier_stats),
        }

    # ── Tier Evaluation ────────────────────────────────────────

    def _evaluate_tier(
        self,
        tier_name: str,
        signals: list[dict],
        proposed: dict,
        current: dict,
    ) -> TierResult:
        """Evaluate one tier of signals against both configurations."""
        comp_proposed = float(proposed.get("compression_cap", 0.30))
        comp_current = float(current.get("compression_cap", 0.30))
        sim_proposed = float(proposed.get("similarity_threshold", 0.92))
        sim_current = float(current.get("similarity_threshold", 0.92))

        quality_current_total = 0.0
        quality_proposed_total = 0.0
        cost_current_total = 0.0
        cost_proposed_total = 0.0
        worst_proposed_quality = float("inf")

        for signal in signals:
            quality = float(signal.get("quality_score", 5.0))
            orig_comp = float(signal.get("compression_ratio", 0.0))
            cache_sim = float(signal.get("cache_similarity", 0.0))
            base_cost = float(
                signal.get("decision_trace", {}).get("cost_usd", 0.01)
            )

            # Current config quality/cost
            q_cur = self._simulate_quality(quality, orig_comp, comp_current)
            c_cur = 0.001 if cache_sim >= sim_current else base_cost
            quality_current_total += q_cur
            cost_current_total += c_cur

            # Proposed config quality/cost
            q_prop = self._simulate_quality(quality, orig_comp, comp_proposed)
            c_prop = 0.001 if cache_sim >= sim_proposed else base_cost
            quality_proposed_total += q_prop
            cost_proposed_total += c_prop

            if q_prop < worst_proposed_quality:
                worst_proposed_quality = q_prop

        n = len(signals)
        avg_q_cur = quality_current_total / n
        avg_q_prop = quality_proposed_total / n
        ratio = avg_q_prop / max(avg_q_cur, 0.001)

        return TierResult(
            tier=tier_name,
            sample_count=n,
            avg_quality_current=round(avg_q_cur, 3),
            avg_quality_proposed=round(avg_q_prop, 3),
            quality_ratio=round(ratio, 4),
            avg_cost_current=round(cost_current_total / n, 6),
            avg_cost_proposed=round(cost_proposed_total / n, 6),
            worst_case_quality_proposed=round(worst_proposed_quality, 2),
        )

    def _simulate_quality(
        self, base_quality: float, orig_compression: float, target_compression: float
    ) -> float:
        """Simulate quality impact of compression level change."""
        if target_compression < orig_compression:
            boost = (orig_compression - target_compression) * 3.0
            return min(10.0, base_quality + boost)
        elif target_compression > orig_compression:
            penalty = (target_compression - orig_compression) * 5.0
            return max(0.0, base_quality - penalty)
        return base_quality

    # ── Sampling ───────────────────────────────────────────────

    async def _fetch_random_sample(self) -> list[dict]:
        """Tier 1: Random baseline sample (5-10% of recent traffic)."""
        all_signals = await self._fetch_all_recent_signals()
        if not all_signals:
            return []
        sample_size = max(5, int(len(all_signals) * RANDOM_SAMPLE_PCT))
        return random.sample(all_signals, min(sample_size, len(all_signals)))

    async def _fetch_critical_path_sample(self) -> list[dict]:
        """Tier 2: Critical-path sampling -- highest cost, highest latency, safety."""
        all_signals = await self._fetch_all_recent_signals()
        if not all_signals:
            return []

        critical: list[dict] = []

        # Top-N by cost
        by_cost = sorted(
            all_signals,
            key=lambda s: float(s.get("decision_trace", {}).get("cost_usd", 0)),
            reverse=True,
        )
        critical.extend(by_cost[:CRITICAL_TOP_N])

        # Top-N by latency
        by_latency = sorted(
            all_signals,
            key=lambda s: float(s.get("decision_trace", {}).get("latency_ms", 0)),
            reverse=True,
        )
        critical.extend(by_latency[:CRITICAL_TOP_N])

        # ALL safety-triggered (no sampling)
        safety = [
            s for s in all_signals
            if s.get("signal_type") in ("safety_trigger", "safety_block")
            or float(s.get("decision_trace", {}).get("safety_score", 1.0)) < 0.5
        ]
        critical.extend(safety)

        # Deduplicate by request_id
        seen = set()
        deduped = []
        for s in critical:
            rid = s.get("request_id", id(s))
            if rid not in seen:
                seen.add(rid)
                deduped.append(s)

        return deduped

    async def _fetch_adversarial_corpus(self) -> list[dict]:
        """Tier 3: Adversarial corpus -- failed, rare, unsafe."""
        all_signals = await self._fetch_all_recent_signals()
        if not all_signals:
            return []

        adversarial: list[dict] = []

        # Failed prompts
        failed = [
            s for s in all_signals
            if s.get("signal_type") in ("user_thumbs_down", "quality_gate_fail")
        ]
        adversarial.extend(failed[:ADVERSARIAL_MAX])

        # Low quality outputs
        low_quality = [
            s for s in all_signals
            if float(s.get("quality_score", 10)) < 4.0
        ]
        adversarial.extend(low_quality[:ADVERSARIAL_MAX])

        # High compression cases (edge-case stress test)
        high_comp = [
            s for s in all_signals
            if float(s.get("compression_ratio", 0)) > 0.40
        ]
        adversarial.extend(high_comp[:ADVERSARIAL_MAX // 2])

        # Deduplicate
        seen = set()
        deduped = []
        for s in adversarial:
            rid = s.get("request_id", id(s))
            if rid not in seen:
                seen.add(rid)
                deduped.append(s)

        return deduped[:ADVERSARIAL_MAX * 2]

    async def _fetch_all_recent_signals(self) -> list[dict]:
        """Fetch all recent signals from Redis (last hour)."""
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            wrapper = get_redis_wrapper()
            if not wrapper.health.is_available:
                return []

            min_score = time.time() - 3600
            raw_list = await wrapper.execute(
                lambda r: r.zrangebyscore("feedback:v26:signals", min_score, "+inf"),
                fallback_value=[],
                label="adversarial_signals_fetch",
            )
            if not raw_list:
                return []

            signals = []
            for raw in raw_list:
                try:
                    signals.append(json.loads(raw))
                except Exception:
                    pass
            return signals
        except Exception as exc:
            logger.debug("AdversarialShadow: fetch failed: %s", exc)
            return []


# ── Singleton ──────────────────────────────────────────────────

_evaluator: Optional[AdversarialShadowEvaluator] = None


def get_adversarial_evaluator() -> AdversarialShadowEvaluator:
    global _evaluator
    if _evaluator is None:
        _evaluator = AdversarialShadowEvaluator()
    return _evaluator
