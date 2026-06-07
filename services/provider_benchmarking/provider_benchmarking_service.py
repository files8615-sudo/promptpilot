"""
Provider Benchmarking and Negotiation Intelligence Service
Tracks: latency, uptime, quality score, cost efficiency,
        regional performance, retry/failover frequency, SLA compliance.
Generates: scorecards, negotiation reports, dynamic weighting.
"""
import asyncio
import json
import logging
import statistics
import time
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Tuple

import redis.asyncio as aioredis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)

# Scoring weights for composite provider score
SCORE_WEIGHTS = {
    "latency": 0.25,
    "uptime": 0.30,
    "quality": 0.20,
    "cost_efficiency": 0.15,
    "reliability": 0.10,
}


@dataclass
class ProviderCallRecord:
    record_id: str
    provider: str
    model: str
    region: str
    latency_ms: float
    success: bool
    error_type: Optional[str]
    input_tokens: int
    output_tokens: int
    cost_usd: float
    quality_score: Optional[float]  # 0-1 from evaluator
    was_retry: bool
    was_failover: bool
    cache_used: bool
    ts: float = field(default_factory=time.time)


@dataclass
class ProviderScorecard:
    provider: str
    model: str
    period_hours: int
    total_calls: int
    success_rate: float          # 0-1
    uptime_pct: float            # 0-100
    p50_latency_ms: float
    p95_latency_ms: float
    p99_latency_ms: float
    avg_cost_per_1k_tokens: float
    avg_quality_score: float     # 0-1
    retry_rate: float            # 0-1
    failover_rate: float         # 0-1
    composite_score: float       # 0-100
    sla_compliance: bool         # meets SLA targets
    cost_efficiency_rank: int
    quality_rank: int
    composite_rank: int


class ProviderBenchmarkingService:
    SLA_TARGETS = {
        "p95_latency_ms": 3000.0,
        "uptime_pct": 99.5,
        "success_rate": 0.99,
    }

    def __init__(self, redis: aioredis.Redis, db: AsyncSession):
        self._redis = redis
        self._db = db

    # ── Record a provider call ────────────────────────────────────────────────

    async def record_call(self, rec: ProviderCallRecord) -> None:
        # Idempotent via record_id
        dedup_key = f"bench:dedup:{rec.record_id}"
        added = await self._redis.set(dedup_key, "1", nx=True, ex=86400)
        if not added:
            return

        # Persist to DB
        await self._db.execute(text("""
            INSERT INTO provider_call_records (
                record_id, provider, model, region,
                latency_ms, success, error_type,
                input_tokens, output_tokens, cost_usd,
                quality_score, was_retry, was_failover, cache_used, created_at
            ) VALUES (
                :record_id, :provider, :model, :region,
                :latency_ms, :success, :error_type,
                :input_tokens, :output_tokens, :cost_usd,
                :quality_score, :was_retry, :was_failover, :cache_used, NOW()
            ) ON CONFLICT (record_id) DO NOTHING
        """), asdict(rec))
        await self._db.commit()

        # Update rolling Redis stats
        await self._update_rolling_stats(rec)

    async def _update_rolling_stats(self, rec: ProviderCallRecord) -> None:
        key = f"bench:rolling:{rec.provider}:{rec.model}"
        pipe = self._redis.pipeline()
        pipe.rpush(f"{key}:latency", rec.latency_ms)
        pipe.ltrim(f"{key}:latency", -1000, -1)
        pipe.incr(f"{key}:total")
        if rec.success:
            pipe.incr(f"{key}:success")
        if rec.was_retry:
            pipe.incr(f"{key}:retries")
        if rec.was_failover:
            pipe.incr(f"{key}:failovers")
        if rec.quality_score is not None:
            pipe.rpush(f"{key}:quality", rec.quality_score)
            pipe.ltrim(f"{key}:quality", -500, -1)
        pipe.expire(f"{key}:latency", 86400 * 7)
        pipe.expire(f"{key}:total", 86400 * 7)
        await pipe.execute()

    # ── Scorecard generation ──────────────────────────────────────────────────

    async def generate_scorecard(
        self, provider: str, model: str, hours: int = 24
    ) -> Optional[ProviderScorecard]:
        result = await self._db.execute(text("""
            SELECT
                COUNT(*) AS total,
                AVG(latency_ms) AS avg_latency,
                PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY latency_ms) AS p50,
                PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95,
                PERCENTILE_CONT(0.99) WITHIN GROUP (ORDER BY latency_ms) AS p99,
                AVG(CASE WHEN success THEN 1.0 ELSE 0.0 END) AS success_rate,
                AVG(cost_usd / NULLIF(input_tokens + output_tokens, 0) * 1000) AS cost_per_1k,
                AVG(quality_score) AS avg_quality,
                AVG(CASE WHEN was_retry THEN 1.0 ELSE 0.0 END) AS retry_rate,
                AVG(CASE WHEN was_failover THEN 1.0 ELSE 0.0 END) AS failover_rate
            FROM provider_call_records
            WHERE provider=:provider AND model=:model
                            AND created_at >= NOW() - (:hours * INTERVAL '1 hour')
        """), {"provider": provider, "model": model, "hours": hours})
        row = result.mappings().one_or_none()
        if not row or not row["total"]:
            return None

        p95 = float(row["p95"] or 0)
        success_rate = float(row["success_rate"] or 0)
        uptime_pct = success_rate * 100
        quality = float(row["avg_quality"] or 0)
        cost_per_1k = float(row["cost_per_1k"] or 0)

        # Composite score (0-100)
        latency_score = max(0, 100 - (p95 / self.SLA_TARGETS["p95_latency_ms"]) * 50)
        uptime_score = min(100, uptime_pct)
        quality_score = quality * 100
        cost_score = max(0, 100 - cost_per_1k * 10)  # Lower cost = higher score
        reliability_score = max(0, 100 - float(row["retry_rate"] or 0) * 100)

        composite = (
            SCORE_WEIGHTS["latency"] * latency_score
            + SCORE_WEIGHTS["uptime"] * uptime_score
            + SCORE_WEIGHTS["quality"] * quality_score
            + SCORE_WEIGHTS["cost_efficiency"] * cost_score
            + SCORE_WEIGHTS["reliability"] * reliability_score
        )

        sla_ok = (
            p95 <= self.SLA_TARGETS["p95_latency_ms"]
            and success_rate >= self.SLA_TARGETS["success_rate"]
            and uptime_pct >= self.SLA_TARGETS["uptime_pct"]
        )

        return ProviderScorecard(
            provider=provider,
            model=model,
            period_hours=hours,
            total_calls=int(row["total"]),
            success_rate=success_rate,
            uptime_pct=uptime_pct,
            p50_latency_ms=float(row["p50"] or 0),
            p95_latency_ms=p95,
            p99_latency_ms=float(row["p99"] or 0),
            avg_cost_per_1k_tokens=cost_per_1k,
            avg_quality_score=quality,
            retry_rate=float(row["retry_rate"] or 0),
            failover_rate=float(row["failover_rate"] or 0),
            composite_score=composite,
            sla_compliance=sla_ok,
            cost_efficiency_rank=0,  # populated by ranking engine
            quality_rank=0,
            composite_rank=0,
        )

    async def rank_all_providers(self, hours: int = 24) -> List[ProviderScorecard]:
        result = await self._db.execute(text("""
            SELECT DISTINCT provider, model FROM provider_call_records
            WHERE created_at >= NOW() - (:hours * INTERVAL '1 hour')
        """), {"hours": hours})
        pairs = [(r["provider"], r["model"]) for r in result.mappings()]
        cards = []
        for provider, model in pairs:
            sc = await self.generate_scorecard(provider, model, hours)
            if sc:
                cards.append(sc)

        # Assign ranks
        by_cost = sorted(cards, key=lambda x: x.avg_cost_per_1k_tokens)
        by_quality = sorted(cards, key=lambda x: x.avg_quality_score, reverse=True)
        by_composite = sorted(cards, key=lambda x: x.composite_score, reverse=True)

        id_map = {(c.provider, c.model): c for c in cards}
        for rank, card in enumerate(by_cost, 1):
            id_map[(card.provider, card.model)].cost_efficiency_rank = rank
        for rank, card in enumerate(by_quality, 1):
            id_map[(card.provider, card.model)].quality_rank = rank
        for rank, card in enumerate(by_composite, 1):
            id_map[(card.provider, card.model)].composite_rank = rank

        return by_composite

    async def get_dynamic_weights(self) -> Dict[str, float]:
        """
        Returns normalized provider weights for routing based on composite scores.
        Higher composite score → higher weight.
        """
        cards = await self.rank_all_providers(hours=6)
        if not cards:
            return {}
        total_score = sum(c.composite_score for c in cards)
        if total_score == 0:
            return {}
        return {
            f"{c.provider}:{c.model}": round(c.composite_score / total_score, 4)
            for c in cards
        }

    async def get_negotiation_report(self, provider: str) -> Dict:
        """Full negotiation intelligence report for a provider."""
        result = await self._db.execute(text("""
            SELECT model, region,
                   COUNT(*) AS calls,
                   AVG(latency_ms) AS avg_latency,
                   PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_latency,
                   AVG(CASE WHEN success THEN 1 ELSE 0 END) AS success_rate,
                   SUM(cost_usd) AS total_spend,
                   AVG(cost_usd / NULLIF(input_tokens + output_tokens,0)*1000) AS cost_per_1k_tokens,
                   SUM(CASE WHEN was_failover THEN 1 ELSE 0 END) AS failovers,
                   SUM(CASE WHEN was_retry THEN 1 ELSE 0 END) AS retries
            FROM provider_call_records
            WHERE provider=:provider AND created_at >= NOW() - INTERVAL '30 days'
            GROUP BY model, region
            ORDER BY total_spend DESC
        """), {"provider": provider})
        rows = [dict(r) for r in result.mappings()]

        # SLA violations
        violations = [
            r for r in rows
            if float(r.get("p95_latency") or 0) > self.SLA_TARGETS["p95_latency_ms"]
            or float(r.get("success_rate") or 1) < self.SLA_TARGETS["success_rate"]
        ]

        return {
            "provider": provider,
            "period_days": 30,
            "models": rows,
            "sla_violations": violations,
            "total_spend_usd": sum(float(r.get("total_spend") or 0) for r in rows),
            "negotiation_leverage": {
                "failover_count": sum(int(r.get("failovers") or 0) for r in rows),
                "sla_violation_count": len(violations),
                "competing_providers": await self._competing_providers(provider),
            },
        }

    async def _competing_providers(self, provider: str) -> List[str]:
        r = await self._db.execute(text("""
            SELECT DISTINCT provider FROM provider_call_records
            WHERE provider != :provider AND created_at >= NOW() - INTERVAL '30 days'
        """), {"provider": provider})
        return [row["provider"] for row in r.mappings()]
