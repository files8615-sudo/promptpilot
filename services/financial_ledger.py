"""
Financial Ledger Service — Component 1A

Source of truth for ALL real-money movements.

Every row = one financial event:
    purchase | refund | subscription_renewal | chargeback | adjustment

Key design decisions:
    1. Amounts stored as Numeric(14,4) — no float drift.
    2. (provider, provider_payment_id) UNIQUE constraint at DB level —
       duplicate Razorpay/Stripe webhooks silently become no-ops.
    3. Tax fields baked in from day 1 — GST / IGST / VAT / EXEMPT.
    4. invoice_number generated atomically via InvoiceSequence row-level lock.
    5. All writes are idempotent: use record_or_get() which does
       INSERT ... ON CONFLICT DO NOTHING and then SELECT.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


# ── Constants ──────────────────────────────────────────────────────────────

HSN_SAC_SAAS = "998314"          # SaaS / IT services SAC code
DEFAULT_CURRENCY = "INR"


# ── DTOs ──────────────────────────────────────────────────────────────────

@dataclass
class FinancialRecord:
    """Immutable snapshot of a financial ledger row."""
    id: int
    user_id: str
    transaction_type: str
    currency: str
    gross_amount: Decimal
    gateway_fee: Decimal
    net_amount: Decimal
    tax_rate: Decimal
    tax_amount: Decimal
    tax_type: Optional[str]
    invoice_number: Optional[str]
    provider: str
    provider_payment_id: Optional[str]
    created_at: datetime
    was_duplicate: bool = False      # True if the record already existed


@dataclass
class FinancialRecordRequest:
    """Input for creating a financial ledger entry."""
    user_id: str
    transaction_type: str            # purchase | refund | renewal | chargeback | adjustment
    currency: str
    gross_amount: Decimal
    gateway_fee: Decimal
    provider: str
    provider_payment_id: str         # gateway payment/order ID — used for idempotency

    # Tax (populated by TaxService before calling here)
    tax_rate: Decimal = Decimal("0")
    tax_amount: Decimal = Decimal("0")
    tax_type: Optional[str] = None   # GST | IGST | VAT | SALES_TAX | EXEMPT
    hsn_sac_code: str = HSN_SAC_SAAS
    tax_country: Optional[str] = None
    tax_region: Optional[str] = None
    customer_gstin: Optional[str] = None

    # Optional overrides
    org_id: Optional[int] = None
    provider_metadata: Optional[dict] = None
    created_by: str = "system"
    generate_invoice: bool = True    # whether to allocate an invoice number


# ── Service ────────────────────────────────────────────────────────────────

class FinancialLedgerService:
    """
    Writes and queries the financial_ledger table.

    All public methods are safe to call multiple times with the same
    provider_payment_id — the DB constraint ensures exactly-once insertion.
    """

    async def record_or_get(
        self,
        db: AsyncSession,
        req: FinancialRecordRequest,
    ) -> FinancialRecord:
        """
        Insert a financial ledger row.  If a row with the same
        (provider, provider_payment_id) already exists, return it
        without modification.

        Returns FinancialRecord with was_duplicate=True on idempotent replay.
        """
        from database.models import FinancialLedger

        net_amount = req.gross_amount - req.gateway_fee - req.tax_amount

        invoice_number: Optional[str] = None
        if req.generate_invoice and req.transaction_type == "purchase":
            invoice_number = await self._next_invoice_number(db)

        # Attempt INSERT — ON CONFLICT (provider, provider_payment_id) DO NOTHING
        stmt = (
            pg_insert(FinancialLedger)
            .values(
                user_id=req.user_id,
                org_id=req.org_id,
                transaction_type=req.transaction_type,
                currency=req.currency,
                gross_amount=req.gross_amount,
                gateway_fee=req.gateway_fee,
                net_amount=net_amount,
                tax_rate=req.tax_rate,
                tax_amount=req.tax_amount,
                tax_type=req.tax_type,
                hsn_sac_code=req.hsn_sac_code,
                tax_country=req.tax_country,
                tax_region=req.tax_region,
                customer_gstin=req.customer_gstin,
                invoice_number=invoice_number,
                provider=req.provider,
                provider_payment_id=req.provider_payment_id,
                provider_metadata=req.provider_metadata,
                created_by=req.created_by,
            )
            .on_conflict_do_nothing(
                constraint="uq_financial_ledger_provider_payment"
            )
            .returning(FinancialLedger.id)
        )

        result = await db.execute(stmt)
        inserted_id = result.scalar_one_or_none()

        if inserted_id is not None:
            # Fresh insert — fetch the full row
            row = await db.get(FinancialLedger, inserted_id)
            logger.info(
                "FinancialLedger: inserted id=%d provider=%s payment_id=%s amount=%s %s",
                inserted_id, req.provider, req.provider_payment_id,
                req.gross_amount, req.currency,
            )
            return self._to_record(row, was_duplicate=False)

        # Conflict — row already existed; fetch it
        existing = await db.execute(
            select(FinancialLedger).where(
                FinancialLedger.provider == req.provider,
                FinancialLedger.provider_payment_id == req.provider_payment_id,
            )
        )
        row = existing.scalar_one()
        logger.info(
            "FinancialLedger: duplicate replay provider=%s payment_id=%s — returning existing id=%d",
            req.provider, req.provider_payment_id, row.id,
        )
        return self._to_record(row, was_duplicate=True)

    async def get_by_user(
        self,
        db: AsyncSession,
        user_id: str,
        limit: int = 50,
        offset: int = 0,
        transaction_type: Optional[str] = None,
    ) -> list[FinancialRecord]:
        """Return paginated financial history for a user."""
        from database.models import FinancialLedger

        q = select(FinancialLedger).where(FinancialLedger.user_id == user_id)
        if transaction_type:
            q = q.where(FinancialLedger.transaction_type == transaction_type)
        q = q.order_by(FinancialLedger.created_at.desc()).limit(limit).offset(offset)

        result = await db.execute(q)
        return [self._to_record(row) for row in result.scalars()]

    async def get_revenue_summary(
        self,
        db: AsyncSession,
        start: datetime,
        end: datetime,
        currency: str = "INR",
    ) -> dict:
        """Aggregate revenue, tax, and gateway fees for a time window."""
        from database.models import FinancialLedger
        from sqlalchemy import func

        q = (
            select(
                func.sum(FinancialLedger.gross_amount).label("total_gross"),
                func.sum(FinancialLedger.gateway_fee).label("total_fees"),
                func.sum(FinancialLedger.tax_amount).label("total_tax"),
                func.sum(FinancialLedger.net_amount).label("total_net"),
                func.count().label("transaction_count"),
            )
            .where(
                FinancialLedger.created_at.between(start, end),
                FinancialLedger.currency == currency,
                FinancialLedger.transaction_type.in_(["purchase", "renewal"]),
            )
        )
        row = (await db.execute(q)).one()
        return {
            "total_gross": float(row.total_gross or 0),
            "total_fees": float(row.total_fees or 0),
            "total_tax": float(row.total_tax or 0),
            "total_net": float(row.total_net or 0),
            "transaction_count": row.transaction_count or 0,
            "currency": currency,
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
        }

    # ── Private ──────────────────────────────────────────────────────────

    async def _next_invoice_number(self, db: AsyncSession) -> str:
        """
        Atomically increment InvoiceSequence and return next number.
        Uses row-level SELECT FOR UPDATE to guarantee gap-free sequencing
        under concurrent invoice generation.
        """
        from database.models import InvoiceSequence

        now = datetime.now(timezone.utc)
        prefix = f"PI-{now.strftime('%Y%m')}"

        # Lock and fetch (or create) the sequence row for this month
        result = await db.execute(
            select(InvoiceSequence)
            .where(InvoiceSequence.prefix == prefix)
            .with_for_update()
        )
        seq_row = result.scalar_one_or_none()

        if seq_row is None:
            seq_row = InvoiceSequence(prefix=prefix, next_seq=1)
            db.add(seq_row)
            await db.flush()

        current_seq = seq_row.next_seq
        seq_row.next_seq = current_seq + 1
        await db.flush()

        return f"{prefix}-{current_seq:06d}"

    @staticmethod
    def _to_record(row, was_duplicate: bool = False) -> FinancialRecord:
        return FinancialRecord(
            id=row.id,
            user_id=row.user_id,
            transaction_type=row.transaction_type,
            currency=row.currency,
            gross_amount=Decimal(str(row.gross_amount)),
            gateway_fee=Decimal(str(row.gateway_fee)),
            net_amount=Decimal(str(row.net_amount)),
            tax_rate=Decimal(str(row.tax_rate)),
            tax_amount=Decimal(str(row.tax_amount)),
            tax_type=row.tax_type,
            invoice_number=row.invoice_number,
            provider=row.provider,
            provider_payment_id=row.provider_payment_id,
            created_at=row.created_at,
            was_duplicate=was_duplicate,
        )


# ── Singleton ──────────────────────────────────────────────────────────────

_service: Optional[FinancialLedgerService] = None


def get_financial_ledger() -> FinancialLedgerService:
    global _service
    if _service is None:
        _service = FinancialLedgerService()
    return _service
