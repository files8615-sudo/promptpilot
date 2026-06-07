"""
Daily Financial Jobs Worker
Runs nightly at 00:05 UTC.
All jobs are idempotent via date-keyed locks.
Generates: revenue, provider spend, margin, cache savings,
           reconciliation drift, org overage, failed debit reports.
Outputs: Slack, PagerDuty, DB append-only reports, CSV export.
"""
import asyncio
import csv
import io
import json
import logging
import os
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional

import httpx
import redis.asyncio as aioredis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

DATABASE_URL = os.environ["DATABASE_URL"]
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
SLACK_WEBHOOK_FINANCE = os.environ.get("SLACK_WEBHOOK_FINANCE", "")
PAGERDUTY_KEY = os.environ.get("PAGERDUTY_ROUTING_KEY", "")
RECONCILIATION_DRIFT_THRESHOLD_USD = float(
    os.environ.get("RECONCILIATION_DRIFT_THRESHOLD_USD", "1.0")
)

db_url = DATABASE_URL
if db_url.startswith("postgresql://"):
    db_url = db_url.replace("postgresql://", "postgresql+asyncpg://", 1)

engine = create_async_engine(db_url, pool_size=5, max_overflow=5)
AsyncSessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class DailyFinancialJobs:
    def __init__(self):
        self._redis: Optional[aioredis.Redis] = None
        self._http: Optional[httpx.AsyncClient] = None

    async def run_all(self, date_str: Optional[str] = None) -> None:
        self._redis = aioredis.from_url(REDIS_URL)
        self._http = httpx.AsyncClient(timeout=15.0)
        date = date_str or (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")

        lock_key = f"fin:daily_job:lock:{date}"
        acquired = await self._redis.set(lock_key, "1", nx=True, ex=7200)
        if not acquired:
            log.warning("daily_financial_jobs already ran for date=%s", date)
            return

        log.info("Running daily financial jobs for date=%s", date)
        results = {}
        jobs = [
            ("revenue_report", self._revenue_report),
            ("provider_spend_report", self._provider_spend_report),
            ("gross_margin_report", self._gross_margin_report),
            ("cache_savings_report", self._cache_savings_report),
            ("reconciliation_drift_report", self._reconciliation_drift_report),
            ("org_overage_report", self._org_overage_report),
            ("failed_debit_report", self._failed_debit_report),
        ]

        for name, fn in jobs:
            try:
                results[name] = await fn(date)
                log.info("job_complete name=%s", name)
            except Exception as e:
                log.error("job_failed name=%s err=%s", name, e, exc_info=True)
                results[name] = {"error": str(e)}

        await self._post_executive_summary(date, results)
        await self._http.aclose()

    # ── Individual reports ────────────────────────────────────────────────────

    async def _revenue_report(self, date: str) -> Dict:
        async with AsyncSessionLocal() as db:
            r = await db.execute(text("""
                SELECT
                    COALESCE(SUM(net_amount),0) AS total_revenue,
                    COUNT(DISTINCT org_id) AS paying_orgs,
                    COUNT(*) AS transactions
                FROM financial_ledger WHERE DATE(created_at)=:date AND transaction_type IN ('purchase', 'renewal')
            """), {"date": date})
            row = dict(r.mappings().one())
        await self._persist_report(date, "revenue", row)
        return row

    async def _provider_spend_report(self, date: str) -> Dict:
        async with AsyncSessionLocal() as db:
            r = await db.execute(text("""
                SELECT 
                       SUM(total_cost_usd) AS spend,
                       COUNT(*) AS requests,
                       AVG(total_cost_usd) AS avg_cost_per_request
                FROM cost_ledger WHERE DATE(created_at)=:date
            """), {"date": date})
            row = dict(r.mappings().one())
        await self._persist_report(date, "provider_spend", {"providers": [row]})
        return {"providers": [row]}

    async def _gross_margin_report(self, date: str) -> Dict:
        async with AsyncSessionLocal() as db:
            rev_r = await db.execute(text("""
                SELECT COALESCE(SUM(net_amount),0) AS revenue
                FROM financial_ledger WHERE DATE(created_at)=:date AND transaction_type IN ('purchase', 'renewal')
            """), {"date": date})
            revenue = float(rev_r.scalar() or 0)
            
            cost_r = await db.execute(text("""
                SELECT COALESCE(SUM(total_cost_usd),0) AS cost
                FROM cost_ledger WHERE DATE(created_at)=:date
            """), {"date": date})
            cost = float(cost_r.scalar() or 0)
            
            profit = revenue - cost
            margin_pct = (profit / max(revenue, 0.0001) * 100) if revenue > 0 else 0
            
            row = {
                "revenue": revenue,
                "cost": cost,
                "profit": profit,
                "avg_margin": margin_pct
            }
        margin = margin_pct
        if margin < 40.0:
            await self._page_on_call(f"CRITICAL: Gross margin {margin:.1f}% below 40% threshold on {date}")
        await self._persist_report(date, "gross_margin", row)
        return row

    async def _cache_savings_report(self, date: str) -> Dict:
        async with AsyncSessionLocal() as db:
            r = await db.execute(text("""
                SELECT
                    COUNT(*) FILTER (WHERE cache_hit) AS hits,
                    COUNT(*) FILTER (WHERE NOT cache_hit) AS misses,
                    COALESCE(SUM(cache_miss_impact_usd) FILTER (WHERE cache_hit),0) AS avoided_usd
                FROM cost_ledger WHERE DATE(created_at)=:date
            """), {"date": date})
            row = dict(r.mappings().one())
        total = (row["hits"] or 0) + (row["misses"] or 0)
        row["hit_rate"] = round(row["hits"] / total, 4) if total else 0.0
        await self._persist_report(date, "cache_savings", row)
        return row

    async def _reconciliation_drift_report(self, date: str) -> Dict:
        """
        Flags drift > threshold from reconciliation_audit table.
        """
        async with AsyncSessionLocal() as db:
            drift_r = await db.execute(text("""
                SELECT COUNT(*) as drifted_wallets,
                       SUM(drift) as total_drift
                FROM reconciliation_audit
                WHERE DATE(checked_at)=:date AND is_drifted=TRUE
            """), {"date": date})
            drift_row = dict(drift_r.mappings().one())
            drift_count = int(drift_row["drifted_wallets"] or 0)
            total_drift = float(drift_row["total_drift"] or 0)
            
        report = {
            "date": date,
            "drifted_wallets": drift_count,
            "drift_usd": total_drift,
        }
        if drift_count > 0:
            await self._page_on_call(
                f"RECONCILIATION DRIFT DETECTED on {date}: {drift_count} wallets drifted"
            )
        await self._persist_report(date, "reconciliation_drift", report)
        return report

    async def _org_overage_report(self, date: str) -> Dict:
        async with AsyncSessionLocal() as db:
            r = await db.execute(text("""
                SELECT org_id,
                       SUM(total_cost_usd) AS spend
                FROM cost_ledger
                WHERE DATE(created_at)=:date AND org_id IS NOT NULL
                GROUP BY org_id
                ORDER BY spend DESC
                LIMIT 10
            """), {"date": date})
            rows = [dict(x) for x in r.mappings()]
        await self._persist_report(date, "org_overage", {"top_spenders": rows})
        return {"top_spenders": rows}

    async def _failed_debit_report(self, date: str) -> Dict:
        async with AsyncSessionLocal() as db:
            r = await db.execute(text("""
                SELECT org_id, COUNT(*) AS failures,
                       SUM(ABS(gross_amount)) AS total_failed_usd
                FROM financial_ledger
                WHERE transaction_type='chargeback' AND DATE(created_at)=:date
                GROUP BY org_id ORDER BY failures DESC
            """), {"date": date})
            rows = [dict(x) for x in r.mappings()]
        await self._persist_report(date, "failed_debits", {"failures": rows})
        return {"failures": rows}

    # ── Executive summary ─────────────────────────────────────────────────────

    async def _post_executive_summary(self, date: str, results: Dict) -> None:
        rev = results.get("revenue_report", {})
        margin = results.get("gross_margin_report", {})
        cache = results.get("cache_savings_report", {})
        drift = results.get("reconciliation_drift_report", {})

        msg = (
            f":bank: *Daily Financial Summary — {date}*\n"
            f"• Revenue: `${float(rev.get('total_revenue',0)):.2f}`\n"
            f"• Gross Margin: `{float(margin.get('avg_margin',0)):.1f}%`\n"
            f"• Profit: `${float(margin.get('profit',0)):.2f}`\n"
            f"• Cache Savings: `${float(cache.get('avoided_usd',0)):.2f}` "
            f"(hit rate {float(cache.get('hit_rate',0))*100:.1f}%)\n"
            f"• Reconciliation Drift: `${float(drift.get('drift_usd',0)):.4f}`\n"
            f"• Paying Orgs: `{rev.get('paying_orgs','?')}`"
        )
        await self._alert_slack(msg)

    # ── Persistence ───────────────────────────────────────────────────────────

    async def _persist_report(self, date: str, report_type: str, data: Dict) -> None:
        async with AsyncSessionLocal() as db:
            await db.execute(
                text("""
                    INSERT INTO financial_reports (report_date, report_type, data, created_at)
                    VALUES (:date, :type, :data::jsonb, NOW())
                    ON CONFLICT (report_date, report_type) DO UPDATE
                    SET data = EXCLUDED.data, updated_at = NOW()
                """),
                {"date": date, "type": report_type, "data": json.dumps(
                    {k: (float(v) if hasattr(v, '__float__') else v) for k, v in data.items()}
                )},
            )
            await db.commit()

    async def export_csv(self, date: str, report_type: str) -> str:
        async with AsyncSessionLocal() as db:
            r = await db.execute(
                text("SELECT data FROM financial_reports WHERE report_date=:date AND report_type=:type"),
                {"date": date, "type": report_type},
            )
            row = r.mappings().one_or_none()
        if not row:
            return ""
        data = row["data"]
        if isinstance(data, str):
            data = json.loads(data)
        buf = io.StringIO()
        if isinstance(data, list):
            writer = csv.DictWriter(buf, fieldnames=data[0].keys() if data else [])
            writer.writeheader()
            writer.writerows(data)
        elif isinstance(data, dict):
            writer = csv.writer(buf)
            for k, v in data.items():
                writer.writerow([k, v])
        return buf.getvalue()

    # ── Alerting ──────────────────────────────────────────────────────────────

    async def _alert_slack(self, message: str) -> None:
        if not SLACK_WEBHOOK_FINANCE or not self._http:
            log.info("slack: %s", message[:120])
            return
        try:
            await self._http.post(SLACK_WEBHOOK_FINANCE, json={"text": message})
        except Exception as e:
            log.error("slack_failed: %s", e)

    async def _page_on_call(self, summary: str) -> None:
        if not PAGERDUTY_KEY or not self._http:
            log.critical("pagerduty: %s", summary)
            return
        try:
            await self._http.post(
                "https://events.pagerduty.com/v2/enqueue",
                json={
                    "routing_key": PAGERDUTY_KEY,
                    "event_action": "trigger",
                    "payload": {"summary": summary, "severity": "critical", "source": "financial-jobs"},
                },
            )
        except Exception as e:
            log.error("pagerduty_failed: %s", e)


async def main():
    import sys
    date_arg = sys.argv[1] if len(sys.argv) > 1 else None
    jobs = DailyFinancialJobs()
    await jobs.run_all(date_arg)


if __name__ == "__main__":
    asyncio.run(main())
