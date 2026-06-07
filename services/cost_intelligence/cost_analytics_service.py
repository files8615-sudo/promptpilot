"""
Cost Analytics Service - Core profitability engine
Idempotent, async, horizontally scalable.
"""
import asyncio
import logging
import math
import time
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional

import redis.asyncio as aioredis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .cost_metrics import (
    REQUEST_COST_USD, REQUEST_REVENUE_USD, REQUEST_PROFIT_USD,
    REQUEST_MARGIN_PCT, TOKENS_INPUT, TOKENS_OUTPUT, TOKEN_EFFICIENCY_RATIO,
    CACHE_HIT_SAVINGS_USD, PROVIDER_COST_USD_TOTAL, USER_COST_USD,
    USER_REVENUE_USD, ROUTING_DOWNGRADE_TOTAL, GLOBAL_BURN_RATE_USD_PER_MIN,
    ANOMALY_DETECTED, COST_SPIKE_RATIO, ORG_BURN_RATE_USD_PER_HOUR,
    ORG_PROJECTED_MONTHLY_SPEND,
)

log = logging.getLogger(__name__)
ANOMALY_Z_THRESHOLD = 3.0
BURN_RATE_WINDOW_SEC = 3600
EMA_ALPHA = 0.1


@dataclass
class RequestCostRecord:
    request_id: str
    org_id: str
    user_id: str
    provider: str
    model: str
    tier: str
    input_tokens: int
    output_tokens: int
    provider_cost_usd: float
    billed_credits: float
    credits_to_usd_rate: float
    cache_hit: bool
    cache_tier: str
    routing_downgrade: bool
    from_model: Optional[str]
    ts: float = 0.0

    def __post_init__(self):
        if self.ts == 0.0:
            self.ts = time.time()

    @property
    def revenue_usd(self) -> float:
        return self.billed_credits * self.credits_to_usd_rate

    @property
    def profit_usd(self) -> float:
        return self.revenue_usd - self.provider_cost_usd

    @property
    def margin_pct(self) -> float:
        if self.revenue_usd == 0:
            return 0.0
        return (self.profit_usd / self.revenue_usd) * 100.0

    @property
    def token_efficiency(self) -> float:
        if self.input_tokens == 0:
            return 0.0
        return self.output_tokens / self.input_tokens


class CostAnalyticsService:
    def __init__(self, redis: aioredis.Redis, db: AsyncSession):
        self._redis = redis
        self._db = db

    async def record(self, rec: RequestCostRecord) -> bool:
        dedup_key = f"cost:dedup:{rec.request_id}"
        added = await self._redis.set(dedup_key, "1", nx=True, ex=86400)
        if not added:
            return False
        await asyncio.gather(
            self._emit_prometheus(rec),
            self._update_burn_rate(rec),
            self._update_ema_baseline(rec),
            self._detect_anomaly(rec),
            self._persist_to_db(rec),
        )
        return True

    async def get_org_profitability(self, org_id: str, hours: int = 24) -> Dict:
        result = await self._db.execute(
            text("""
                SELECT
                    COALESCE(SUM(revenue_usd),0) AS revenue,
                    COALESCE(SUM(provider_cost_usd),0) AS cost,
                    COALESCE(SUM(revenue_usd - provider_cost_usd),0) AS profit,
                    COUNT(*) AS request_count
                FROM cost_records
                WHERE org_id=:org_id AND created_at >= NOW() - (:hours * INTERVAL '1 hour')
            """),
            {"org_id": org_id, "hours": hours},
        )
        row = result.mappings().one_or_none()
        return dict(row) if row else {}

    async def get_provider_margin_analysis(self) -> List[Dict]:
        result = await self._db.execute(text("""
            SELECT provider, model,
                   COUNT(*) AS requests,
                   SUM(revenue_usd) AS total_revenue,
                   SUM(provider_cost_usd) AS total_cost,
                   SUM(revenue_usd - provider_cost_usd) AS total_profit,
                   AVG(margin_pct) AS avg_margin_pct
            FROM cost_records
            WHERE created_at >= NOW() - INTERVAL '24 hours'
            GROUP BY provider, model
            ORDER BY total_profit DESC
        """))
        return [dict(r) for r in result.mappings()]

    async def get_cache_savings_report(
        self, org_id: Optional[str] = None, days: int = 7
    ) -> Dict:
        cond = "AND org_id=:org_id" if org_id else ""
        result = await self._db.execute(
            text(f"""
                SELECT
                    COUNT(*) FILTER (WHERE cache_hit) AS hits,
                    COUNT(*) FILTER (WHERE NOT cache_hit) AS misses,
                    COALESCE(SUM(provider_cost_usd) FILTER (WHERE cache_hit),0) AS avoided
                FROM cost_records
                WHERE created_at >= NOW() - (:days * INTERVAL '1 day') {cond}
            """),
            {"days": days, "org_id": org_id},
        )
        row = result.mappings().one()
        total = (row["hits"] or 0) + (row["misses"] or 0)
        return {
            "cache_hits": row["hits"],
            "cache_misses": row["misses"],
            "hit_rate": round(row["hits"] / total, 4) if total else 0.0,
            "cost_avoided_usd": float(row["avoided"] or 0),
        }

    async def get_burn_rate(self, org_id: Optional[str] = None) -> Dict:
        key = f"cost:burn:{'global' if not org_id else org_id}"
        data = await self._redis.hgetall(key)
        usd_per_min = float(data.get(b"usd_per_min", 0))
        return {
            "usd_per_min": round(usd_per_min, 6),
            "usd_per_hour": round(usd_per_min * 60, 4),
            "projected_monthly": round(usd_per_min * 60 * 24 * 30, 2),
        }

    async def _emit_prometheus(self, rec: RequestCostRecord) -> None:
        labels = [rec.org_id, rec.provider, rec.model, rec.tier]
        REQUEST_COST_USD.labels(*labels).observe(rec.provider_cost_usd)
        REQUEST_REVENUE_USD.labels(*labels).observe(rec.revenue_usd)
        REQUEST_PROFIT_USD.labels(*labels).observe(rec.profit_usd)
        REQUEST_MARGIN_PCT.labels(rec.org_id, rec.provider, rec.model).observe(rec.margin_pct)
        TOKENS_INPUT.labels(rec.org_id, rec.provider, rec.model).inc(rec.input_tokens)
        TOKENS_OUTPUT.labels(rec.org_id, rec.provider, rec.model).inc(rec.output_tokens)
        if rec.input_tokens:
            TOKEN_EFFICIENCY_RATIO.labels(rec.org_id, rec.provider, rec.model).observe(rec.token_efficiency)
        PROVIDER_COST_USD_TOTAL.labels(rec.provider, rec.model, "default").inc(rec.provider_cost_usd)
        if rec.cache_hit:
            CACHE_HIT_SAVINGS_USD.labels(rec.org_id, rec.cache_tier).inc(rec.provider_cost_usd)
        USER_COST_USD.labels(rec.org_id, rec.user_id).inc(rec.provider_cost_usd)
        USER_REVENUE_USD.labels(rec.org_id, rec.user_id).inc(rec.revenue_usd)
        if rec.routing_downgrade and rec.from_model:
            ROUTING_DOWNGRADE_TOTAL.labels(rec.org_id, rec.from_model, rec.model, "cost_guard").inc()

    async def _update_burn_rate(self, rec: RequestCostRecord) -> None:
        now = time.time()
        for scope, key in [(rec.org_id, f"cost:burn:window:{rec.org_id}"), ("global", "cost:burn:window:global")]:
            pipe = self._redis.pipeline()
            pipe.zadd(key, {f"{rec.request_id}:{rec.provider_cost_usd}": now})
            pipe.zremrangebyscore(key, "-inf", now - BURN_RATE_WINDOW_SEC)
            pipe.expire(key, BURN_RATE_WINDOW_SEC * 2)
            await pipe.execute()
            members = await self._redis.zrangebyscore(key, now - BURN_RATE_WINDOW_SEC, "+inf", withscores=True)
            total_cost = 0.0
            for m, _ in members:
                raw = m.decode() if isinstance(m, bytes) else str(m)
                parts = raw.split(":")
                if len(parts) >= 2:
                    try:
                        total_cost += float(parts[-1])
                    except ValueError:
                        pass
            usd_per_min = total_cost / (BURN_RATE_WINDOW_SEC / 60)
            burn_key = f"cost:burn:{scope}"
            await self._redis.hset(burn_key, mapping={"usd_per_min": str(usd_per_min)})
            await self._redis.expire(burn_key, BURN_RATE_WINDOW_SEC * 2)
            if scope == "global":
                GLOBAL_BURN_RATE_USD_PER_MIN.set(usd_per_min)
            else:
                ORG_BURN_RATE_USD_PER_HOUR.labels(scope).set(usd_per_min * 60)
                ORG_PROJECTED_MONTHLY_SPEND.labels(scope).set(usd_per_min * 60 * 24 * 30)

    async def _update_ema_baseline(self, rec: RequestCostRecord) -> None:
        key = f"cost:ema:{rec.org_id}"
        raw = await self._redis.hgetall(key)
        ema = float(raw.get(b"ema", 0.0) or 0.0)
        ema_sq = float(raw.get(b"ema_sq", 0.0) or 0.0)
        ema = EMA_ALPHA * rec.provider_cost_usd + (1 - EMA_ALPHA) * ema
        ema_sq = EMA_ALPHA * rec.provider_cost_usd ** 2 + (1 - EMA_ALPHA) * ema_sq
        await self._redis.hset(key, mapping={"ema": str(ema), "ema_sq": str(ema_sq)})
        await self._redis.expire(key, 86400 * 7)

    async def _detect_anomaly(self, rec: RequestCostRecord) -> None:
        key = f"cost:ema:{rec.org_id}"
        raw = await self._redis.hgetall(key)
        ema = float(raw.get(b"ema", 0.0) or 0.0)
        ema_sq = float(raw.get(b"ema_sq", 0.0) or 0.0)
        variance = max(ema_sq - ema ** 2, 0.0)
        std = math.sqrt(variance) if variance > 0 else 0.0
        if std == 0:
            return
        z = (rec.provider_cost_usd - ema) / std
        if z > ANOMALY_Z_THRESHOLD:
            severity = "critical" if z > ANOMALY_Z_THRESHOLD * 2 else "warning"
            ANOMALY_DETECTED.labels(rec.org_id, "cost_spike", severity).inc()
            COST_SPIKE_RATIO.labels(rec.org_id).set(rec.provider_cost_usd / max(ema, 1e-9))
            log.warning("cost_anomaly org=%s z=%.2f severity=%s", rec.org_id, z, severity)

    async def _persist_to_db(self, rec: RequestCostRecord) -> None:
        await self._db.execute(
            text("""
                INSERT INTO cost_records (
                    request_id, org_id, user_id, provider, model, tier,
                    input_tokens, output_tokens, provider_cost_usd, revenue_usd,
                    profit_usd, margin_pct, cache_hit, cache_tier,
                    routing_downgrade, from_model, created_at
                ) VALUES (
                    :request_id, :org_id, :user_id, :provider, :model, :tier,
                    :input_tokens, :output_tokens, :provider_cost_usd, :revenue_usd,
                    :profit_usd, :margin_pct, :cache_hit, :cache_tier,
                    :routing_downgrade, :from_model, NOW()
                ) ON CONFLICT (request_id) DO NOTHING
            """),
            {
                **{k: v for k, v in asdict(rec).items()},
                "revenue_usd": rec.revenue_usd,
                "profit_usd": rec.profit_usd,
                "margin_pct": rec.margin_pct,
            },
        )
        await self._db.commit()
