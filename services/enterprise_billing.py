"""
Enterprise Billing Service — Component 9

Seat + usage hybrid billing for organizations.

Billing models:
    flat        — fixed pool for all seats
    per_seat    — base + (seat_count × per_seat_rate)
    hybrid      — flat base + per-seat energy + overage
    usage_only  — pure pay-as-you-go
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


@dataclass
class OrgUsageSummary:
    org_id: int
    billing_model: str
    seat_count: int
    pool_total: Decimal
    pool_used: Decimal
    pool_remaining: Decimal
    overage_used: Decimal
    overage_enabled: bool
    overage_cap: Optional[Decimal]
    pool_pct_used: float


@dataclass
class InvoiceBreakdown:
    org_id: int
    period_label: str           # e.g. "2026-05"
    base_amount: Decimal
    seat_charges: Decimal
    usage_charges: Decimal
    overage_charges: Decimal
    subtotal: Decimal
    tax_amount: Decimal
    total: Decimal
    currency: str = "INR"


@dataclass
class BudgetCheckResult:
    allowed: bool
    available_points: Decimal
    reason: str


class EnterpriseBillingService:

    async def get_org_config(self, db: AsyncSession, org_id: int):
        """Fetch OrgBillingConfig, returns None if not configured."""
        from database.models import OrgBillingConfig
        result = await db.execute(
            select(OrgBillingConfig).where(OrgBillingConfig.org_id == org_id)
        )
        return result.scalar_one_or_none()

    async def get_org_usage_summary(self, db: AsyncSession, org_id: int) -> OrgUsageSummary:
        """Return current period pool usage for an org."""
        from database.models import OrgBillingConfig, EnergyLedger

        config = await self.get_org_config(db, org_id)
        if config is None:
            return OrgUsageSummary(
                org_id=org_id, billing_model="flat",
                seat_count=1, pool_total=Decimal("0"), pool_used=Decimal("0"),
                pool_remaining=Decimal("0"), overage_used=Decimal("0"),
                overage_enabled=False, overage_cap=None, pool_pct_used=0.0,
            )

        # Total pool = shared_pool + (seat_count × energy_per_seat)
        pool_total = (
            Decimal(str(config.shared_pool_points))
            + Decimal(str(config.seat_count)) * Decimal(str(config.energy_per_seat))
        )

        # Pool used = SUM of debits for this org this period
        result = await db.execute(
            select(func.sum(EnergyLedger.delta_points)).where(
                EnergyLedger.org_id == org_id,
                EnergyLedger.delta_points < 0,
            )
        )
        used_raw = result.scalar_one_or_none()
        pool_used = abs(Decimal(str(used_raw))) if used_raw else Decimal("0")

        pool_remaining = max(Decimal("0"), pool_total - pool_used)
        overage_used = max(Decimal("0"), pool_used - pool_total)
        pool_pct = float(pool_used / pool_total * 100) if pool_total > 0 else 0.0

        return OrgUsageSummary(
            org_id=org_id,
            billing_model=config.billing_model,
            seat_count=config.seat_count,
            pool_total=pool_total,
            pool_used=pool_used,
            pool_remaining=pool_remaining,
            overage_used=overage_used,
            overage_enabled=config.overage_enabled,
            overage_cap=Decimal(str(config.overage_cap_points)) if config.overage_cap_points else None,
            pool_pct_used=round(pool_pct, 1),
        )

    async def check_org_budget(
        self, db: AsyncSession, org_id: int, estimated_cost_points: Decimal
    ) -> BudgetCheckResult:
        """Check if org can afford the estimated cost."""
        summary = await self.get_org_usage_summary(db, org_id)

        if summary.pool_remaining >= estimated_cost_points:
            return BudgetCheckResult(
                allowed=True,
                available_points=summary.pool_remaining,
                reason="within_pool",
            )

        if summary.overage_enabled:
            overage_after = summary.overage_used + estimated_cost_points
            if summary.overage_cap and overage_after > summary.overage_cap:
                return BudgetCheckResult(
                    allowed=False,
                    available_points=Decimal("0"),
                    reason=f"overage_cap_exceeded:{summary.overage_cap}",
                )
            return BudgetCheckResult(
                allowed=True,
                available_points=estimated_cost_points,
                reason="overage_allowed",
            )

        return BudgetCheckResult(
            allowed=False,
            available_points=summary.pool_remaining,
            reason="pool_exhausted_no_overage",
        )

    async def calculate_invoice(
        self,
        db: AsyncSession,
        org_id: int,
        period_label: str,              # "2026-05"
        base_amount_inr: Decimal,
        per_seat_rate_inr: Decimal,
        currency: str = "INR",
    ) -> InvoiceBreakdown:
        """Calculate invoice for a billing period."""
        config = await self.get_org_config(db, org_id)
        summary = await self.get_org_usage_summary(db, org_id)

        seat_charges = Decimal("0")
        if config and config.billing_model in ("per_seat", "hybrid"):
            seat_charges = per_seat_rate_inr * Decimal(str(config.seat_count))

        overage_charges = Decimal("0")
        if config and config.overage_enabled and config.overage_rate_per_1k and summary.overage_used > 0:
            overage_charges = (
                summary.overage_used / 1000 * Decimal(str(config.overage_rate_per_1k))
            ).quantize(Decimal("0.01"))

        subtotal = base_amount_inr + seat_charges + overage_charges

        # Basic 18% GST for India
        from services.tax_service import get_tax_service
        tax = get_tax_service().calculate(subtotal, "IN")

        return InvoiceBreakdown(
            org_id=org_id,
            period_label=period_label,
            base_amount=base_amount_inr,
            seat_charges=seat_charges,
            usage_charges=Decimal("0"),
            overage_charges=overage_charges,
            subtotal=subtotal,
            tax_amount=tax.tax_amount,
            total=tax.total,
            currency=currency,
        )


_service: Optional[EnterpriseBillingService] = None

def get_enterprise_billing() -> EnterpriseBillingService:
    global _service
    if _service is None:
        _service = EnterpriseBillingService()
    return _service
