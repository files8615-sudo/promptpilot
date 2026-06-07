"""
SLO/SLA Management Service
Defines, tracks, and alerts on all platform SLOs.
Error budgets, burn-rate alerts, compliance exports.
"""
import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from enum import Enum
from typing import Dict, List, Optional, Tuple

import redis.asyncio as aioredis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)


class SLOName(str, Enum):
    WALLET_CORRECTNESS = "wallet_correctness"
    BILLING_DURABILITY = "billing_durability"
    WEBSOCKET_LATENCY = "websocket_latency"
    INFERENCE_LATENCY = "inference_latency"
    FAILOVER_RECOVERY = "failover_recovery"
    RECONCILIATION_DRIFT = "reconciliation_drift"
    QUEUE_DURABILITY = "queue_durability"


@dataclass
class SLODefinition:
    name: SLOName
    description: str
    target_pct: float          # e.g. 99.9
    window_days: int           # rolling window
    measurement_query: str     # SQL returning (good_count, total_count)
    alert_burn_rate_1h: float  # x times normal burn rate for 1h alert
    alert_burn_rate_6h: float  # x times normal burn rate for 6h alert
    p_window: str              # '1 hour' or '6 hours' for burn rate calc


# ── SLO Definitions ───────────────────────────────────────────────────────────

SLO_REGISTRY: List[SLODefinition] = [
    SLODefinition(
        name=SLOName.WALLET_CORRECTNESS,
        description="Wallet balance never goes negative; every debit has matching reservation",
        target_pct=99.99,
        window_days=30,
        measurement_query="""
            SELECT COUNT(*) FILTER (WHERE balance >= 0) AS good_count, COUNT(*) AS total_count
            FROM wallet_snapshots WHERE created_at >= NOW() - (:days * INTERVAL '1 day')
        """,
        alert_burn_rate_1h=14.4,
        alert_burn_rate_6h=6.0,
        p_window="1 hour",
    ),
    SLODefinition(
        name=SLOName.BILLING_DURABILITY,
        description="Billing events persisted durably; zero lost events",
        target_pct=99.99,
        window_days=30,
        measurement_query="""
            SELECT COUNT(*) FILTER (WHERE status='processed') AS good_count, COUNT(*) AS total_count
            FROM billing_outbox WHERE created_at >= NOW() - (:days * INTERVAL '1 day')
        """,
        alert_burn_rate_1h=14.4,
        alert_burn_rate_6h=6.0,
        p_window="1 hour",
    ),
    SLODefinition(
        name=SLOName.WEBSOCKET_LATENCY,
        description="WebSocket message delivery P99 < 500ms",
        target_pct=99.5,
        window_days=7,
        measurement_query="""
            SELECT COUNT(*) FILTER (WHERE latency_ms < 500) AS good_count, COUNT(*) AS total_count
            FROM ws_message_latency WHERE created_at >= NOW() - (:days * INTERVAL '1 day')
        """,
        alert_burn_rate_1h=36.0,
        alert_burn_rate_6h=6.0,
        p_window="1 hour",
    ),
    SLODefinition(
        name=SLOName.INFERENCE_LATENCY,
        description="AI inference P95 < 3000ms",
        target_pct=99.0,
        window_days=7,
        measurement_query="""
            SELECT COUNT(*) FILTER (WHERE latency_ms < 3000) AS good_count, COUNT(*) AS total_count
            FROM provider_call_records WHERE created_at >= NOW() - (:days * INTERVAL '1 day')
        """,
        alert_burn_rate_1h=36.0,
        alert_burn_rate_6h=6.0,
        p_window="1 hour",
    ),
    SLODefinition(
        name=SLOName.FAILOVER_RECOVERY,
        description="Provider failover completes in < 5 seconds",
        target_pct=99.9,
        window_days=30,
        measurement_query="""
            SELECT COUNT(*) FILTER (WHERE recovery_ms < 5000) AS good_count, COUNT(*) AS total_count
            FROM failover_events WHERE created_at >= NOW() - (:days * INTERVAL '1 day')
        """,
        alert_burn_rate_1h=14.4,
        alert_burn_rate_6h=6.0,
        p_window="1 hour",
    ),
    SLODefinition(
        name=SLOName.RECONCILIATION_DRIFT,
        description="Reconciliation drift < $1.00/day",
        target_pct=99.9,
        window_days=30,
        measurement_query="""
            SELECT COUNT(*) FILTER (WHERE drift_usd < 1.0) AS good_count, COUNT(*) AS total_count
            FROM financial_reports WHERE report_type='reconciliation_drift'
              AND report_date >= NOW() - (:days * INTERVAL '1 day')
        """,
        alert_burn_rate_1h=14.4,
        alert_burn_rate_6h=6.0,
        p_window="1 hour",
    ),
    SLODefinition(
        name=SLOName.QUEUE_DURABILITY,
        description="Zero message loss in Redis Streams event bus",
        target_pct=99.99,
        window_days=30,
        measurement_query="""
            SELECT COUNT(*) FILTER (WHERE delivered = TRUE) AS good_count, COUNT(*) AS total_count
            FROM event_bus_records WHERE created_at >= NOW() - (:days * INTERVAL '1 day')
        """,
        alert_burn_rate_1h=14.4,
        alert_burn_rate_6h=6.0,
        p_window="1 hour",
    ),
]


@dataclass
class SLOStatus:
    name: str
    target_pct: float
    current_pct: float
    error_budget_remaining_pct: float
    error_budget_consumed_pct: float
    good_count: int
    total_count: int
    window_days: int
    sla_compliant: bool
    burn_rate_1h: float
    burn_rate_6h: float
    alert_1h: bool
    alert_6h: bool


class SLOManagementService:
    def __init__(self, redis: aioredis.Redis, db: AsyncSession):
        self._redis = redis
        self._db = db

    async def evaluate_slo(self, slo: SLODefinition) -> SLOStatus:
        result = await self._db.execute(
            text(slo.measurement_query.replace(":days", str(slo.window_days)))
        )
        row = result.mappings().one_or_none()
        good = int(row["good_count"] or 0) if row else 0
        total = int(row["total_count"] or 1) if row else 1
        current_pct = (good / total) * 100 if total else 100.0

        # Error budget
        allowed_error_rate = (100 - slo.target_pct) / 100
        actual_error_rate = max(0, (total - good) / total) if total else 0
        budget_remaining = max(0, (allowed_error_rate - actual_error_rate) / allowed_error_rate * 100)
        budget_consumed = 100 - budget_remaining

        # Burn rate (1h and 6h windows)
        burn_1h = await self._calc_burn_rate(slo, 1)
        burn_6h = await self._calc_burn_rate(slo, 6)
        alert_1h = burn_1h > slo.alert_burn_rate_1h
        alert_6h = burn_6h > slo.alert_burn_rate_6h

        status = SLOStatus(
            name=slo.name.value,
            target_pct=slo.target_pct,
            current_pct=round(current_pct, 4),
            error_budget_remaining_pct=round(budget_remaining, 2),
            error_budget_consumed_pct=round(budget_consumed, 2),
            good_count=good,
            total_count=total,
            window_days=slo.window_days,
            sla_compliant=current_pct >= slo.target_pct,
            burn_rate_1h=round(burn_1h, 2),
            burn_rate_6h=round(burn_6h, 2),
            alert_1h=alert_1h,
            alert_6h=alert_6h,
        )

        # Cache in Redis for dashboard
        await self._redis.setex(
            f"slo:status:{slo.name.value}",
            300,
            json.dumps(status.__dict__),
        )
        return status

    async def evaluate_all_slos(self) -> List[SLOStatus]:
        statuses = []
        for slo in SLO_REGISTRY:
            try:
                status = await self.evaluate_slo(slo)
                statuses.append(status)
            except Exception as e:
                log.error("slo_eval_error slo=%s err=%s", slo.name.value, e)
        return statuses

    async def get_slo_dashboard(self) -> List[Dict]:
        statuses = await self.evaluate_all_slos()
        return [s.__dict__ for s in statuses]

    async def get_error_budget_report(self) -> Dict:
        statuses = await self.evaluate_all_slos()
        critical = [s for s in statuses if s.error_budget_remaining_pct < 10]
        warning = [s for s in statuses if 10 <= s.error_budget_remaining_pct < 25]
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "slos": [s.__dict__ for s in statuses],
            "critical_slos": [s.name for s in critical],
            "warning_slos": [s.name for s in warning],
            "all_compliant": all(s.sla_compliant for s in statuses),
        }

    async def export_compliance_report(self, month: str) -> Dict:
        """Export SLA compliance report for a given month (YYYY-MM)."""
        result = await self._db.execute(
            text("""
                SELECT slo_name, AVG(current_pct) AS avg_pct,
                       MIN(current_pct) AS min_pct,
                       SUM(CASE WHEN sla_compliant THEN 1 ELSE 0 END) AS compliant_days,
                       COUNT(*) AS total_days
                FROM slo_snapshots
                WHERE TO_CHAR(snapshot_at, 'YYYY-MM') = :month
                GROUP BY slo_name
            """),
            {"month": month},
        )
        return {
            "month": month,
            "slos": [dict(r) for r in result.mappings()],
        }

    async def _calc_burn_rate(self, slo: SLODefinition, hours: int) -> float:
        """
        Burn rate = (error rate in window) / (allowed error rate for full period).
        Returns multiple of normal burn rate.
        """
        try:
            result = await self._db.execute(
                text(slo.measurement_query.replace(":days", f"{hours}/24.0"))
            )
            row = result.mappings().one_or_none()
            if not row or not row["total_count"]:
                return 0.0
            good = int(row["good_count"] or 0)
            total = int(row["total_count"] or 1)
            actual_error_rate = (total - good) / total
            allowed_error_rate = (100 - slo.target_pct) / 100
            if allowed_error_rate == 0:
                return 0.0
            return actual_error_rate / allowed_error_rate
        except Exception:
            return 0.0

    async def persist_snapshot(self) -> None:
        """Persist current SLO status to DB for historical tracking."""
        statuses = await self.evaluate_all_slos()
        async with self._db.begin():
            for s in statuses:
                await self._db.execute(
                    text("""
                        INSERT INTO slo_snapshots (
                            slo_name, target_pct, current_pct, error_budget_remaining_pct,
                            sla_compliant, burn_rate_1h, burn_rate_6h, snapshot_at
                        ) VALUES (
                            :name, :target, :current, :budget, :compliant, :br1, :br6, NOW()
                        )
                    """),
                    {
                        "name": s.name, "target": s.target_pct, "current": s.current_pct,
                        "budget": s.error_budget_remaining_pct, "compliant": s.sla_compliant,
                        "br1": s.burn_rate_1h, "br6": s.burn_rate_6h,
                    },
                )
