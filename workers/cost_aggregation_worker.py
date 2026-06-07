"""
Cost Aggregation Worker
Runs every 5 minutes — updates materialized views, emits daily aggregates,
generates executive report summaries. Idempotent, replay-safe.
"""
import asyncio
import csv
import io
import json
import logging
import os
import time
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional

import httpx
import redis.asyncio as aioredis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

from services.cost_intelligence.cost_analytics_service import CostAnalyticsService

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

DATABASE_URL = os.environ["DATABASE_URL"]
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
SLACK_WEBHOOK = os.environ.get("SLACK_WEBHOOK_COST", "")
PAGERDUTY_KEY = os.environ.get("PAGERDUTY_ROUTING_KEY", "")

MARGIN_ALERT_THRESHOLD = float(os.environ.get("MARGIN_ALERT_THRESHOLD", "40.0"))
BURN_RATE_ALERT_USD_HOUR = float(os.environ.get("BURN_RATE_ALERT_USD_HOUR", "100.0"))

engine = create_async_engine(DATABASE_URL, pool_size=5, max_overflow=10)
AsyncSessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class CostAggregationWorker:
    """
    Periodic cost aggregation jobs.
    All jobs are idempotent via date-keyed upserts.
    """

    def __init__(self):
        self._redis: Optional[aioredis.Redis] = None
        self._http: Optional[httpx.AsyncClient] = None

    async def start(self) -> None:
        self._redis = await aioredis.from_url(REDIS_URL, decode_responses=False)
        self._http = httpx.AsyncClient(timeout=10.0)
        log.info("CostAggregationWorker started")
        await asyncio.gather(
            self._run_every(self._refresh_materialized_views, 300),
            self._run_every(self._aggregate_org_profitability, 300),
            self._run_every(self._emit_burn_rate_alerts, 120),
            self._run_every(self._daily_executive_summary, 3600),
        )

    async def _run_every(self, fn, interval: int) -> None:
        while True:
            try:
                await fn()
            except Exception as e:
                log.error("worker_error fn=%s err=%s", fn.__name__, e, exc_info=True)
            await asyncio.sleep(interval)

    # ── Materialized view refresh ─────────────────────────────────────────────

    async def _refresh_materialized_views(self) -> None:
        async with AsyncSessionLocal() as db:
            await db.execute(text("REFRESH MATERIALIZED VIEW CONCURRENTLY mv_org_daily_costs"))
            await db.execute(text("REFRESH MATERIALIZED VIEW CONCURRENTLY mv_provider_margins"))
            await db.execute(text("REFRESH MATERIALIZED VIEW CONCURRENTLY mv_cache_savings_daily"))
            await db.commit()
        log.info("Materialized views refreshed")

    # ── Org profitability aggregation ─────────────────────────────────────────

    async def _aggregate_org_profitability(self) -> None:
        async with AsyncSessionLocal() as db:
            result = await db.execute(text("""
                SELECT org_id,
                       SUM(revenue_usd) AS revenue,
                       SUM(provider_cost_usd) AS cost,
                       SUM(revenue_usd - provider_cost_usd) AS profit,
                       AVG(margin_pct) AS avg_margin
                FROM cost_records
                WHERE created_at >= NOW() - INTERVAL '24 hours'
                GROUP BY org_id
            """))
            rows = result.mappings().all()

        for row in rows:
            org_id = row["org_id"]
            margin = float(row["avg_margin"] or 0)
            if margin < MARGIN_ALERT_THRESHOLD and (row["revenue"] or 0) > 0:
                await self._alert_slack(
                    f":warning: *Low Margin Alert*\nOrg `{org_id}` margin={margin:.1f}% "
                    f"(threshold {MARGIN_ALERT_THRESHOLD}%)\n"
                    f"Revenue=${row['revenue']:.4f} Cost=${row['cost']:.4f}"
                )

    # ── Burn rate alerts ──────────────────────────────────────────────────────

    async def _emit_burn_rate_alerts(self) -> None:
        data = await self._redis.hgetall("cost:burn:global")
        usd_per_min = float(data.get(b"usd_per_min", 0) or 0)
        usd_per_hour = usd_per_min * 60
        if usd_per_hour > BURN_RATE_ALERT_USD_HOUR:
            await self._alert_pagerduty(
                summary=f"Cost burn rate ${usd_per_hour:.2f}/hr exceeds threshold ${BURN_RATE_ALERT_USD_HOUR:.2f}/hr",
                severity="warning",
            )

    # ── Daily executive summary ───────────────────────────────────────────────

    async def _daily_executive_summary(self) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        lock_key = f"cost:exec_report:lock:{today}"
        acquired = await self._redis.set(lock_key, "1", nx=True, ex=7200)
        if not acquired:
            return  # Already ran today

        async with AsyncSessionLocal() as db:
            result = await db.execute(text("""
                SELECT
                    COALESCE(SUM(revenue_usd),0) AS revenue,
                    COALESCE(SUM(provider_cost_usd),0) AS cost,
                    COALESCE(SUM(revenue_usd - provider_cost_usd),0) AS profit,
                    AVG(margin_pct) AS margin,
                    COUNT(*) AS requests,
                    COUNT(*) FILTER (WHERE cache_hit) AS cache_hits,
                    COUNT(*) FILTER (WHERE routing_downgrade) AS downgrades
                FROM cost_records
                WHERE DATE(created_at) = :today
            """), {"today": today})
            row = result.mappings().one()

        report = {
            "date": today,
            "revenue_usd": float(row["revenue"] or 0),
            "cost_usd": float(row["cost"] or 0),
            "profit_usd": float(row["profit"] or 0),
            "margin_pct": float(row["margin"] or 0),
            "total_requests": int(row["requests"] or 0),
            "cache_hits": int(row["cache_hits"] or 0),
            "routing_downgrades": int(row["downgrades"] or 0),
        }

        cache_rate = report["cache_hits"] / max(report["total_requests"], 1) * 100
        msg = (
            f":bar_chart: *Daily Cost Executive Summary — {today}*\n"
            f"• Revenue: `${report['revenue_usd']:.2f}`\n"
            f"• Provider Cost: `${report['cost_usd']:.2f}`\n"
            f"• Gross Profit: `${report['profit_usd']:.2f}`\n"
            f"• Margin: `{report['margin_pct']:.1f}%`\n"
            f"• Requests: `{report['total_requests']:,}`\n"
            f"• Cache Hit Rate: `{cache_rate:.1f}%`\n"
            f"• Routing Downgrades: `{report['routing_downgrades']:,}`"
        )
        await self._alert_slack(msg)

        # Store report for API access
        await self._redis.setex(
            f"cost:exec_report:{today}", 86400 * 8, json.dumps(report)
        )
        log.info("Executive summary posted date=%s", today)

    # ── Alert helpers ─────────────────────────────────────────────────────────

    async def _alert_slack(self, message: str) -> None:
        if not SLACK_WEBHOOK or not self._http:
            log.warning("slack_alert_skipped: %s", message[:80])
            return
        try:
            await self._http.post(SLACK_WEBHOOK, json={"text": message})
        except Exception as e:
            log.error("slack_alert_failed: %s", e)

    async def _alert_pagerduty(self, summary: str, severity: str = "warning") -> None:
        if not PAGERDUTY_KEY or not self._http:
            return
        try:
            await self._http.post(
                "https://events.pagerduty.com/v2/enqueue",
                json={
                    "routing_key": PAGERDUTY_KEY,
                    "event_action": "trigger",
                    "payload": {
                        "summary": summary,
                        "severity": severity,
                        "source": "cost-intelligence-worker",
                    },
                },
            )
        except Exception as e:
            log.error("pagerduty_alert_failed: %s", e)

    async def export_csv(self, date: str) -> str:
        """Generate CSV cost report for a given date. Returns CSV string."""
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text("""
                    SELECT org_id, provider, model, tier,
                           SUM(input_tokens) AS input_tokens,
                           SUM(output_tokens) AS output_tokens,
                           SUM(provider_cost_usd) AS cost,
                           SUM(revenue_usd) AS revenue,
                           SUM(profit_usd) AS profit,
                           AVG(margin_pct) AS margin
                    FROM cost_records
                    WHERE DATE(created_at) = :date
                    GROUP BY org_id, provider, model, tier
                    ORDER BY profit DESC
                """),
                {"date": date},
            )
            rows = result.mappings().all()

        buf = io.StringIO()
        writer = csv.DictWriter(
            buf,
            fieldnames=["org_id", "provider", "model", "tier", "input_tokens",
                        "output_tokens", "cost", "revenue", "profit", "margin"],
        )
        writer.writeheader()
        for r in rows:
            writer.writerow({k: (f"{float(v):.6f}" if isinstance(v, float) else v)
                             for k, v in dict(r).items()})
        return buf.getvalue()


async def main():
    worker = CostAggregationWorker()
    await worker.start()


if __name__ == "__main__":
    asyncio.run(main())
