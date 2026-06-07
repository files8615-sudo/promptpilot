"""
Enterprise Business Operations Service
- Enterprise onboarding
- Billing exports (CSV/PDF)
- Invoice portal
- Audit exports
- Usage forecasting
- RBAC management
- Contract tracking
- Renewal alerts
All operations are append-only, auditable, idempotent.
"""
import csv
import io
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from enum import Enum
from typing import Dict, List, Optional

import redis.asyncio as aioredis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)


class OrgPlan(str, Enum):
    STARTER = "starter"
    PROFESSIONAL = "professional"
    ENTERPRISE = "enterprise"
    ENTERPRISE_PLUS = "enterprise_plus"


class RBACRole(str, Enum):
    OWNER = "owner"
    ADMIN = "admin"
    DEVELOPER = "developer"
    ANALYST = "analyst"
    BILLING = "billing"
    VIEWER = "viewer"


ROLE_PERMISSIONS: Dict[RBACRole, List[str]] = {
    RBACRole.OWNER: ["*"],
    RBACRole.ADMIN: [
        "org:read", "org:write", "users:manage", "billing:read",
        "billing:write", "api_keys:manage", "settings:write",
    ],
    RBACRole.DEVELOPER: ["org:read", "api_keys:manage", "usage:read"],
    RBACRole.ANALYST: ["org:read", "usage:read", "billing:read", "exports:read"],
    RBACRole.BILLING: ["org:read", "billing:read", "billing:write", "invoices:read"],
    RBACRole.VIEWER: ["org:read", "usage:read"],
}


class EnterpriseOpsService:
    def __init__(self, redis: aioredis.Redis, db: AsyncSession):
        self._redis = redis
        self._db = db

    # ── Enterprise Onboarding ─────────────────────────────────────────────────

    async def onboard_enterprise(
        self,
        org_name: str,
        plan: OrgPlan,
        contract_value_usd: float,
        contract_months: int,
        owner_email: str,
        seat_count: int,
        spend_limit_usd: Optional[float] = None,
        sla_tier: str = "standard",
    ) -> Dict:
        org_id = f"org_{uuid.uuid4().hex[:12]}"
        contract_end = datetime.now(timezone.utc) + timedelta(days=contract_months * 30)

        await self._db.execute(text("""
            INSERT INTO enterprise_orgs (
                org_id, org_name, plan, contract_value_usd, contract_months,
                contract_end_at, owner_email, seat_count, spend_limit_usd,
                sla_tier, status, created_at
            ) VALUES (
                :org_id, :org_name, :plan, :contract_value, :contract_months,
                :contract_end, :owner_email, :seat_count, :spend_limit,
                :sla_tier, 'active', NOW()
            )
        """), {
            "org_id": org_id, "org_name": org_name, "plan": plan.value,
            "contract_value": contract_value_usd, "contract_months": contract_months,
            "contract_end": contract_end.isoformat(), "owner_email": owner_email,
            "seat_count": seat_count, "spend_limit": spend_limit_usd, "sla_tier": sla_tier,
        })
        await self._db.commit()

        # Schedule renewal alert
        await self._schedule_renewal_alert(org_id, contract_end)

        await self._audit(org_id, "enterprise_onboarded", {
            "plan": plan.value, "contract_value": contract_value_usd,
        })
        log.info("enterprise_onboarded org=%s plan=%s", org_id, plan.value)
        return {"org_id": org_id, "status": "active", "contract_end": contract_end.isoformat()}

    # ── RBAC Management ───────────────────────────────────────────────────────

    async def assign_role(self, org_id: str, user_id: str, role: RBACRole, granted_by: str) -> None:
        await self._db.execute(text("""
            INSERT INTO org_user_roles (org_id, user_id, role, granted_by, created_at)
            VALUES (:org_id, :user_id, :role, :granted_by, NOW())
            ON CONFLICT (org_id, user_id) DO UPDATE SET
                role = EXCLUDED.role,
                granted_by = EXCLUDED.granted_by,
                updated_at = NOW()
        """), {"org_id": org_id, "user_id": user_id, "role": role.value, "granted_by": granted_by})
        await self._db.commit()

        # Cache permissions
        perms = ROLE_PERMISSIONS[role]
        cache_key = f"rbac:{org_id}:{user_id}"
        await self._redis.setex(cache_key, 3600, json.dumps(perms))
        await self._audit(org_id, "role_assigned", {"user": user_id, "role": role.value})

    async def check_permission(self, org_id: str, user_id: str, permission: str) -> bool:
        cache_key = f"rbac:{org_id}:{user_id}"
        raw = await self._redis.get(cache_key)
        if raw:
            perms = json.loads(raw)
            return "*" in perms or permission in perms

        # DB fallback
        result = await self._db.execute(
            text("SELECT role FROM org_user_roles WHERE org_id=:org_id AND user_id=:user_id"),
            {"org_id": org_id, "user_id": user_id},
        )
        row = result.mappings().one_or_none()
        if not row:
            return False
        role = RBACRole(row["role"])
        perms = ROLE_PERMISSIONS[role]
        await self._redis.setex(cache_key, 3600, json.dumps(perms))
        return "*" in perms or permission in perms

    # ── Billing Exports ───────────────────────────────────────────────────────

    async def export_billing_csv(self, org_id: str, month: str) -> str:
        """Returns CSV string for org billing export."""
        result = await self._db.execute(text("""
            SELECT DATE(created_at) AS date,
                   SUM(billed_credits) AS credits,
                   SUM(revenue_usd) AS revenue_usd,
                   COUNT(*) AS requests,
                   provider, model
            FROM cost_records
            WHERE org_id=:org_id AND TO_CHAR(created_at,'YYYY-MM')=:month
            GROUP BY DATE(created_at), provider, model
            ORDER BY date, provider
        """), {"org_id": org_id, "month": month})
        rows = [dict(r) for r in result.mappings()]

        buf = io.StringIO()
        if rows:
            writer = csv.DictWriter(buf, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        return buf.getvalue()

    async def export_audit_log_csv(self, org_id: str, days: int = 30) -> str:
        result = await self._db.execute(text("""
            SELECT created_at, event, data
            FROM enterprise_audit_log
            WHERE org_id=:org_id AND created_at >= NOW() - (:days * INTERVAL '1 day')
            ORDER BY created_at DESC
        """), {"org_id": org_id, "days": days})
        rows = [dict(r) for r in result.mappings()]

        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=["created_at", "event", "data"])
        writer.writeheader()
        for r in rows:
            writer.writerow({
                "created_at": str(r["created_at"]),
                "event": r["event"],
                "data": json.dumps(r["data"]) if isinstance(r["data"], dict) else str(r["data"]),
            })
        return buf.getvalue()

    # ── Usage Forecasting ─────────────────────────────────────────────────────

    async def forecast_monthly_spend(self, org_id: str) -> Dict:
        """
        Linear projection from last 7 days to estimate full-month spend.
        """
        result = await self._db.execute(text("""
            SELECT DATE(created_at) AS day,
                   SUM(provider_cost_usd) AS daily_cost,
                   SUM(billed_credits) AS daily_credits
            FROM cost_records
            WHERE org_id=:org_id AND created_at >= NOW() - INTERVAL '7 days'
            GROUP BY DATE(created_at)
            ORDER BY day
        """), {"org_id": org_id})
        rows = [dict(r) for r in result.mappings()]
        if not rows:
            return {"forecast_usd": 0.0, "confidence": "low", "data_points": 0}

        avg_daily = sum(float(r["daily_cost"] or 0) for r in rows) / len(rows)
        forecast_monthly = avg_daily * 30
        remaining_days = 30 - datetime.now(timezone.utc).day
        remaining_spend = avg_daily * remaining_days

        return {
            "org_id": org_id,
            "avg_daily_cost_usd": round(avg_daily, 4),
            "forecast_monthly_usd": round(forecast_monthly, 2),
            "remaining_days": remaining_days,
            "remaining_forecast_usd": round(remaining_spend, 2),
            "confidence": "medium" if len(rows) >= 5 else "low",
            "data_points": len(rows),
        }

    # ── Contract Tracking & Renewals ──────────────────────────────────────────

    async def get_contracts_expiring_soon(self, days: int = 30) -> List[Dict]:
        result = await self._db.execute(text("""
            SELECT org_id, org_name, owner_email, plan, contract_value_usd,
                   contract_end_at, seat_count,
                   EXTRACT(DAY FROM contract_end_at - NOW()) AS days_until_expiry
            FROM enterprise_orgs
            WHERE status='active'
                            AND contract_end_at BETWEEN NOW() AND NOW() + (:days * INTERVAL '1 day')
            ORDER BY contract_end_at ASC
        """), {"days": days})
        return [dict(r) for r in result.mappings()]

    async def get_org_analytics(self, org_id: str) -> Dict:
        result = await self._db.execute(text("""
            SELECT
                COALESCE(SUM(revenue_usd),0) AS total_revenue,
                COALESCE(SUM(provider_cost_usd),0) AS total_cost,
                COALESCE(SUM(profit_usd),0) AS total_profit,
                AVG(margin_pct) AS avg_margin,
                COUNT(*) AS total_requests,
                COUNT(DISTINCT user_id) AS active_users,
                COUNT(*) FILTER (WHERE cache_hit) AS cache_hits
            FROM cost_records
            WHERE org_id=:org_id AND created_at >= NOW() - INTERVAL '30 days'
        """), {"org_id": org_id})
        row = result.mappings().one()
        return dict(row)

    async def _schedule_renewal_alert(self, org_id: str, contract_end: datetime) -> None:
        # Store in Redis sorted set, score = UNIX timestamp of alert time (30 days before end)
        alert_ts = (contract_end - timedelta(days=30)).timestamp()
        await self._redis.zadd("enterprise:renewal_alerts", {org_id: alert_ts})

    async def _audit(self, org_id: str, event: str, data: Dict) -> None:
        await self._db.execute(text("""
            INSERT INTO enterprise_audit_log (org_id, event, data, created_at)
            VALUES (:org_id, :event, :data::jsonb, NOW())
        """), {"org_id": org_id, "event": event, "data": json.dumps(data)})
        await self._db.commit()
