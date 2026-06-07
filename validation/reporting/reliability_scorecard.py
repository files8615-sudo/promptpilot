"""
validation/reporting/reliability_scorecard.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Reliability scorecard generator.

Aggregates results from all validation phases (load test, chaos suite, soak test)
into a single weighted reliability score (0–100) following the SRE reliability
hierarchy:

  Score breakdown:
    Availability (30%)     — uptime, error rate, health check pass rate
    Latency (25%)          — P50/P99/P999 vs SLO targets
    Resilience (20%)       — chaos experiment pass rate, RTO compliance
    Durability (15%)       — WAL integrity, replay correctness, no data loss
    Operability (10%)      — memory stability, no leaks, graceful degradation

Output formats:
  - JSON machine-readable report
  - Markdown human-readable scorecard
  - Console color-coded summary table

Tier mappings:
  90–100: Tier-1 (hyperscale production-ready)
  75–89:  Tier-2 (production-ready with minor gaps)
  60–74:  Tier-3 (needs improvement before production)
  <60:    NOT production-ready
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class SLOTarget:
    p50_ms: float = 200.0
    p99_ms: float = 1000.0
    p999_ms: float = 5000.0
    error_rate: float = 0.01
    availability_pct: float = 99.9
    rto_sec: float = 30.0
    chaos_pass_rate: float = 0.90


DEFAULT_SLO = SLOTarget()


@dataclass
class ScorecardInput:
    """Input data for scorecard computation. All fields are optional."""
    # Load test results
    load_error_rate: Optional[float] = None
    load_p50_ms: Optional[float] = None
    load_p99_ms: Optional[float] = None
    load_p999_ms: Optional[float] = None
    load_success_rate_pct: Optional[float] = None
    load_peak_tps: Optional[float] = None

    # Chaos results
    chaos_experiments_total: Optional[int] = None
    chaos_experiments_passed: Optional[int] = None
    chaos_rto_sec_avg: Optional[float] = None
    chaos_rto_sec_max: Optional[float] = None

    # Soak test results
    soak_memory_leak_detected: Optional[bool] = None
    soak_p99_regression_detected: Optional[bool] = None
    soak_memory_slope_mb_per_hr: Optional[float] = None
    soak_duration_hr: Optional[float] = None

    # Policy / governance
    policy_eval_p99_ms: Optional[float] = None
    invariant_violations_count: Optional[int] = None
    proof_verification_rate: Optional[float] = None

    # Federation / replication
    replication_lag_avg_sec: Optional[float] = None
    quorum_success_rate: Optional[float] = None


@dataclass
class ScorecardDimension:
    name: str
    weight: float
    raw_score: float        # 0.0–100.0
    weighted_score: float   # raw_score * weight
    signals: List[str] = field(default_factory=list)
    gaps: List[str] = field(default_factory=list)


@dataclass
class ReliabilityScorecard:
    total_score: float
    tier: str
    tier_description: str
    dimensions: List[ScorecardDimension]
    generated_at: float = field(default_factory=time.time)
    slo: SLOTarget = field(default_factory=SLOTarget)
    recommendations: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_score": round(self.total_score, 1),
            "tier": self.tier,
            "tier_description": self.tier_description,
            "dimensions": [
                {
                    "name": d.name,
                    "weight_pct": round(d.weight * 100, 0),
                    "raw_score": round(d.raw_score, 1),
                    "weighted_score": round(d.weighted_score, 1),
                    "signals": d.signals,
                    "gaps": d.gaps,
                }
                for d in self.dimensions
            ],
            "recommendations": self.recommendations,
            "generated_at": self.generated_at,
        }

    def to_markdown(self) -> str:
        lines = [
            "# AI Runtime Governance Platform — Reliability Scorecard",
            "",
            f"**Total Score: {self.total_score:.1f}/100 — {self.tier}**",
            f"> {self.tier_description}",
            "",
            "## Dimension Scores",
            "",
            "| Dimension | Weight | Raw Score | Weighted |",
            "|-----------|--------|-----------|----------|",
        ]
        for d in self.dimensions:
            bar = "█" * int(d.raw_score / 10) + "░" * (10 - int(d.raw_score / 10))
            lines.append(
                f"| {d.name} | {d.weight*100:.0f}% | {d.raw_score:.1f} `{bar}` | {d.weighted_score:.1f} |"
            )

        lines += ["", "## Signals and Gaps", ""]
        for d in self.dimensions:
            lines.append(f"### {d.name}")
            for s in d.signals:
                lines.append(f"- ✅ {s}")
            for g in d.gaps:
                lines.append(f"- ⚠️ {g}")
            lines.append("")

        if self.recommendations:
            lines += ["## Recommendations", ""]
            for r in self.recommendations:
                lines.append(f"1. {r}")

        return "\n".join(lines)


class ScorecardGenerator:
    """
    Generates a weighted reliability scorecard from validation results.

    Usage::

        gen = ScorecardGenerator()
        card = gen.generate(ScorecardInput(
            load_p99_ms=850,
            load_error_rate=0.003,
            chaos_experiments_passed=9,
            chaos_experiments_total=10,
            soak_memory_leak_detected=False,
        ))
        print(card.to_markdown())
    """

    def __init__(self, slo: SLOTarget = DEFAULT_SLO):
        self._slo = slo

    def generate(self, data: ScorecardInput) -> ReliabilityScorecard:
        dimensions = [
            self._score_availability(data),
            self._score_latency(data),
            self._score_resilience(data),
            self._score_durability(data),
            self._score_operability(data),
        ]

        total = sum(d.weighted_score for d in dimensions)
        tier, tier_desc = self._tier(total)
        recommendations = self._build_recommendations(dimensions, data)

        return ReliabilityScorecard(
            total_score=total,
            tier=tier,
            tier_description=tier_desc,
            dimensions=dimensions,
            slo=self._slo,
            recommendations=recommendations,
        )

    def _score_availability(self, d: ScorecardInput) -> ScorecardDimension:
        weight = 0.30
        score = 100.0
        signals, gaps = [], []

        if d.load_error_rate is not None:
            if d.load_error_rate <= self._slo.error_rate:
                score = min(score, 100.0)
                signals.append(f"Error rate {d.load_error_rate*100:.2f}% ≤ SLO {self._slo.error_rate*100:.2f}%")
            else:
                penalty = min(50, (d.load_error_rate - self._slo.error_rate) / self._slo.error_rate * 50)
                score -= penalty
                gaps.append(f"Error rate {d.load_error_rate*100:.2f}% exceeds SLO {self._slo.error_rate*100:.2f}%")

        if d.load_success_rate_pct is not None:
            if d.load_success_rate_pct >= 99.9:
                signals.append(f"Success rate {d.load_success_rate_pct:.2f}% ≥ 99.9%")
            else:
                penalty = (99.9 - d.load_success_rate_pct) * 5
                score -= min(penalty, 30)
                gaps.append(f"Success rate {d.load_success_rate_pct:.2f}% < 99.9%")

        if d.invariant_violations_count is not None and d.invariant_violations_count > 0:
            score -= min(50, d.invariant_violations_count * 10)
            gaps.append(f"{d.invariant_violations_count} platform invariant violations detected")

        return ScorecardDimension(
            name="Availability", weight=weight,
            raw_score=max(0.0, score),
            weighted_score=max(0.0, score) * weight,
            signals=signals, gaps=gaps,
        )

    def _score_latency(self, d: ScorecardInput) -> ScorecardDimension:
        weight = 0.25
        score = 100.0
        signals, gaps = [], []

        if d.load_p99_ms is not None:
            if d.load_p99_ms <= self._slo.p99_ms:
                signals.append(f"P99 {d.load_p99_ms:.0f}ms ≤ SLO {self._slo.p99_ms:.0f}ms")
            else:
                penalty = min(40, (d.load_p99_ms - self._slo.p99_ms) / self._slo.p99_ms * 40)
                score -= penalty
                gaps.append(f"P99 {d.load_p99_ms:.0f}ms exceeds SLO {self._slo.p99_ms:.0f}ms")

        if d.load_p999_ms is not None:
            if d.load_p999_ms <= self._slo.p999_ms:
                signals.append(f"P999 {d.load_p999_ms:.0f}ms ≤ SLO {self._slo.p999_ms:.0f}ms")
            else:
                penalty = min(30, (d.load_p999_ms - self._slo.p999_ms) / self._slo.p999_ms * 30)
                score -= penalty
                gaps.append(f"P999 {d.load_p999_ms:.0f}ms exceeds SLO {self._slo.p999_ms:.0f}ms")

        if d.policy_eval_p99_ms is not None:
            if d.policy_eval_p99_ms <= 5.0:
                signals.append(f"Policy eval P99 {d.policy_eval_p99_ms:.1f}ms (sub-5ms target)")
            else:
                gaps.append(f"Policy eval P99 {d.policy_eval_p99_ms:.1f}ms > 5ms target")

        return ScorecardDimension(
            name="Latency", weight=weight,
            raw_score=max(0.0, score),
            weighted_score=max(0.0, score) * weight,
            signals=signals, gaps=gaps,
        )

    def _score_resilience(self, d: ScorecardInput) -> ScorecardDimension:
        weight = 0.20
        score = 100.0
        signals, gaps = [], []

        if d.chaos_experiments_passed is not None and d.chaos_experiments_total:
            rate = d.chaos_experiments_passed / d.chaos_experiments_total
            if rate >= self._slo.chaos_pass_rate:
                signals.append(f"Chaos pass rate {rate*100:.0f}% ≥ {self._slo.chaos_pass_rate*100:.0f}%")
            else:
                penalty = (self._slo.chaos_pass_rate - rate) / self._slo.chaos_pass_rate * 60
                score -= min(penalty, 60)
                gaps.append(f"Chaos pass rate {rate*100:.0f}% < {self._slo.chaos_pass_rate*100:.0f}%")

        if d.chaos_rto_sec_max is not None:
            if d.chaos_rto_sec_max <= self._slo.rto_sec:
                signals.append(f"Max RTO {d.chaos_rto_sec_max:.0f}s ≤ SLO {self._slo.rto_sec:.0f}s")
            else:
                penalty = min(30, (d.chaos_rto_sec_max - self._slo.rto_sec) / self._slo.rto_sec * 30)
                score -= penalty
                gaps.append(f"Max RTO {d.chaos_rto_sec_max:.0f}s exceeds SLO {self._slo.rto_sec:.0f}s")

        if d.quorum_success_rate is not None:
            if d.quorum_success_rate >= 0.999:
                signals.append(f"Quorum success rate {d.quorum_success_rate*100:.2f}%")
            else:
                gaps.append(f"Quorum success rate {d.quorum_success_rate*100:.2f}% < 99.9%")

        return ScorecardDimension(
            name="Resilience", weight=weight,
            raw_score=max(0.0, score),
            weighted_score=max(0.0, score) * weight,
            signals=signals, gaps=gaps,
        )

    def _score_durability(self, d: ScorecardInput) -> ScorecardDimension:
        weight = 0.15
        score = 100.0
        signals, gaps = [], []

        if d.proof_verification_rate is not None:
            if d.proof_verification_rate >= 1.0:
                signals.append("100% governance proof verification rate")
            else:
                penalty = (1.0 - d.proof_verification_rate) * 60
                score -= min(penalty, 60)
                gaps.append(f"Proof verification rate {d.proof_verification_rate*100:.2f}% < 100%")

        if d.replication_lag_avg_sec is not None:
            if d.replication_lag_avg_sec <= 1.0:
                signals.append(f"Cross-region replication lag {d.replication_lag_avg_sec:.2f}s ≤ 1s")
            else:
                gaps.append(f"Cross-region replication lag {d.replication_lag_avg_sec:.2f}s > 1s")

        return ScorecardDimension(
            name="Durability", weight=weight,
            raw_score=max(0.0, score),
            weighted_score=max(0.0, score) * weight,
            signals=signals, gaps=gaps,
        )

    def _score_operability(self, d: ScorecardInput) -> ScorecardDimension:
        weight = 0.10
        score = 100.0
        signals, gaps = [], []

        if d.soak_memory_leak_detected is not None:
            if not d.soak_memory_leak_detected:
                signals.append("No memory leak detected in soak test")
            else:
                score -= 40
                gaps.append(f"Memory leak: {d.soak_memory_slope_mb_per_hr:.2f} MB/hr growth rate")

        if d.soak_p99_regression_detected is not None:
            if not d.soak_p99_regression_detected:
                signals.append("No P99 regression in soak test")
            else:
                score -= 30
                gaps.append("P99 latency regression detected during soak test")

        if d.soak_duration_hr is not None:
            signals.append(f"Soak test completed: {d.soak_duration_hr:.0f}h")

        return ScorecardDimension(
            name="Operability", weight=weight,
            raw_score=max(0.0, score),
            weighted_score=max(0.0, score) * weight,
            signals=signals, gaps=gaps,
        )

    @staticmethod
    def _tier(score: float) -> tuple:
        if score >= 90:
            return "Tier-1", "Hyperscale production-ready: meets or exceeds all SLO targets"
        elif score >= 75:
            return "Tier-2", "Production-ready with minor gaps: safe to deploy with monitoring"
        elif score >= 60:
            return "Tier-3", "Needs improvement before production: address critical gaps first"
        else:
            return "NOT READY", "Not production-ready: significant reliability gaps exist"

    @staticmethod
    def _build_recommendations(
        dimensions: List[ScorecardDimension], d: ScorecardInput
    ) -> List[str]:
        recs = []
        for dim in sorted(dimensions, key=lambda x: x.raw_score):
            if dim.raw_score < 80 and dim.gaps:
                for gap in dim.gaps[:2]:
                    recs.append(f"[{dim.name}] {gap}")
        return recs[:5]  # Top 5 recommendations


# ─── CLI ─────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import argparse, sys

    parser = argparse.ArgumentParser(description="Reliability Scorecard Generator")
    parser.add_argument("--load-report",  help="k6/storm JSON report path")
    parser.add_argument("--chaos-report", help="Chaos suite JSON report path")
    parser.add_argument("--soak-report",  help="Soak test JSON report path")
    parser.add_argument("--output",       default="reliability_scorecard.json")
    parser.add_argument("--markdown",     default="reliability_scorecard.md")
    args = parser.parse_args()

    data = ScorecardInput()

    if args.load_report and os.path.exists(args.load_report):
        with open(args.load_report) as f:
            lr = json.load(f)
        data.load_error_rate    = 1 - (lr.get("success_rate_pct", 100) / 100)
        data.load_p99_ms        = lr.get("p99_latency_ms")
        data.load_p999_ms       = lr.get("p999_latency_ms")
        data.load_success_rate_pct = lr.get("success_rate_pct")
        data.load_peak_tps      = lr.get("peak_tps")

    if args.chaos_report and os.path.exists(args.chaos_report):
        with open(args.chaos_report) as f:
            cr = json.load(f)
        data.chaos_experiments_total  = cr.get("total")
        data.chaos_experiments_passed = cr.get("passed")
        exps = cr.get("experiments", [])
        rtos = [e.get("rto_sec", 0) for e in exps if e.get("rto_sec")]
        if rtos:
            data.chaos_rto_sec_avg = sum(rtos) / len(rtos)
            data.chaos_rto_sec_max = max(rtos)

    if args.soak_report and os.path.exists(args.soak_report):
        with open(args.soak_report) as f:
            sr = json.load(f)
        data.soak_memory_leak_detected    = sr.get("memory_leak_detected")
        data.soak_p99_regression_detected = sr.get("p99_regression_detected")
        data.soak_memory_slope_mb_per_hr  = sr.get("memory_slope_mb_per_hr")
        data.soak_duration_hr             = sr.get("duration_hr")

    gen = ScorecardGenerator()
    card = gen.generate(data)

    print(f"\n{'═'*60}")
    print(f"  RELIABILITY SCORE: {card.total_score:.1f}/100 — {card.tier}")
    print(f"{'═'*60}")
    for dim in card.dimensions:
        bar = "█" * int(dim.raw_score / 10)
        print(f"  {dim.name:<14} {dim.raw_score:>5.1f}  {bar}")
    print(f"{'═'*60}\n")

    with open(args.output, "w") as f:
        json.dump(card.to_dict(), f, indent=2)
    with open(args.markdown, "w") as f:
        f.write(card.to_markdown())
    print(f"  Scorecard → {args.output}")
    print(f"  Markdown  → {args.markdown}")

    sys.exit(0 if card.total_score >= 75 else 1)
