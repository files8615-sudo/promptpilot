"""
Energy Ledger Service — Component 1B

Source of truth for virtual Energy Point balance.
    Balance = SELECT SUM(delta_points) FROM energy_ledger WHERE user_id = :uid

Idempotency key format:
    Payment credits:  '{provider}:{provider_payment_id}'
    Usage debits:     '{user_id}:{client_request_id}'
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

REASON_PURCHASE     = "purchase_credit"
REASON_USAGE        = "usage_debit"
REASON_REFUND       = "refund_credit"
REASON_BONUS        = "bonus"
REASON_EXPIRY       = "expiry"
REASON_ADMIN        = "admin_adjustment"
REASON_RESERVATION  = "reservation_finalize"


@dataclass
class EnergyEntry:
    id: int
    user_id: str
    delta_points: Decimal
    reason: str
    idempotency_key: str
    related_request_id: Optional[str]
    balance_after: Optional[Decimal]
    was_duplicate: bool = False


@dataclass
class CreditRequest:
    user_id: str
    delta_points: Decimal
    reason: str
    idempotency_key: str
    description: Optional[str] = None
    org_id: Optional[int] = None
    related_financial_id: Optional[int] = None


@dataclass
class DebitRequest:
    user_id: str
    delta_points: Decimal
    reason: str
    idempotency_key: str
    description: Optional[str] = None
    org_id: Optional[int] = None
    related_request_id: Optional[str] = None
    reservation_id: Optional[int] = None


class EnergyLedgerService:
    """Idempotent writes and queries against energy_ledger table."""

    async def credit(self, db: AsyncSession, req: CreditRequest) -> EnergyEntry:
        """Add energy points. Duplicate idempotency_key is a no-op."""
        if req.delta_points <= 0:
            raise ValueError(f"Credit delta must be positive, got {req.delta_points}")
        return await self._write(
            db=db, user_id=req.user_id, org_id=req.org_id,
            delta_points=req.delta_points, reason=req.reason,
            idempotency_key=req.idempotency_key, description=req.description,
            related_financial_id=req.related_financial_id,
        )

    async def debit(self, db: AsyncSession, req: DebitRequest) -> EnergyEntry:
        """Remove energy points. delta_points is positive — stored negative."""
        if req.delta_points <= 0:
            raise ValueError(f"Debit delta must be positive, got {req.delta_points}")
        return await self._write(
            db=db, user_id=req.user_id, org_id=req.org_id,
            delta_points=-req.delta_points, reason=req.reason,
            idempotency_key=req.idempotency_key, description=req.description,
            related_request_id=req.related_request_id,
            reservation_id=req.reservation_id,
        )

    async def get_authoritative_balance(self, db: AsyncSession, user_id: str) -> Decimal:
        """True balance from ledger SUM. Use only for reconciliation."""
        from database.models import EnergyLedger
        result = await db.execute(
            select(func.sum(EnergyLedger.delta_points)).where(EnergyLedger.user_id == user_id)
        )
        total = result.scalar_one_or_none()
        return Decimal(str(total)) if total is not None else Decimal("0")

    async def get_history(self, db: AsyncSession, user_id: str, limit: int = 50,
                          offset: int = 0, reason: Optional[str] = None) -> list[EnergyEntry]:
        from database.models import EnergyLedger
        q = select(EnergyLedger).where(EnergyLedger.user_id == user_id)
        if reason:
            q = q.where(EnergyLedger.reason == reason)
        q = q.order_by(EnergyLedger.created_at.desc()).limit(limit).offset(offset)
        result = await db.execute(q)
        return [self._to_entry(row) for row in result.scalars()]

    async def _write(self, db: AsyncSession, user_id: str, delta_points: Decimal,
                     reason: str, idempotency_key: str, org_id=None, description=None,
                     related_request_id=None, related_financial_id=None,
                     reservation_id=None) -> EnergyEntry:
        from database.models import EnergyLedger
        stmt = (
            pg_insert(EnergyLedger)
            .values(user_id=user_id, org_id=org_id, delta_points=delta_points,
                    reason=reason, idempotency_key=idempotency_key,
                    description=description, related_request_id=related_request_id,
                    related_financial_id=related_financial_id, reservation_id=reservation_id)
            .on_conflict_do_nothing(constraint="uq_energy_ledger_idempotency")
            .returning(EnergyLedger.id)
        )
        result = await db.execute(stmt)
        inserted_id = result.scalar_one_or_none()

        if inserted_id is not None:
            row = await db.get(EnergyLedger, inserted_id)
            logger.info("EnergyLedger: %s user=%s delta=%s key=%s",
                        "credit" if delta_points > 0 else "debit", user_id, delta_points, idempotency_key)
            return self._to_entry(row, was_duplicate=False)

        existing = await db.execute(
            select(EnergyLedger).where(EnergyLedger.idempotency_key == idempotency_key)
        )
        # LEDGER-5 FIX: Use scalar_one_or_none() to guard against the row being
        # concurrently deleted (e.g. admin cleanup) between the insert and re-query.
        row = existing.scalar_one_or_none()
        if row is None:
            # Edge case: insert skipped due to conflict, but row was deleted concurrently.
            # Treat as a successful no-op (idempotent) — return a synthetic entry.
            logger.warning(
                "EnergyLedger: duplicate key=%s but row not found after conflict — "
                "likely concurrent deletion; returning synthetic no-op entry",
                idempotency_key,
            )
            return EnergyEntry(
                id=-1, user_id=user_id, delta_points=delta_points, reason=reason,
                idempotency_key=idempotency_key, related_request_id=related_request_id,
                balance_after=None, was_duplicate=True,
            )
        logger.info("EnergyLedger: duplicate key=%s returning id=%d", idempotency_key, row.id)
        return self._to_entry(row, was_duplicate=True)

    @staticmethod
    def _to_entry(row, was_duplicate: bool = False) -> EnergyEntry:
        return EnergyEntry(
            id=row.id, user_id=row.user_id,
            delta_points=Decimal(str(row.delta_points)), reason=row.reason,
            idempotency_key=row.idempotency_key,
            related_request_id=row.related_request_id,
            balance_after=Decimal(str(row.balance_after)) if row.balance_after is not None else None,
            was_duplicate=was_duplicate,
        )


_service: Optional[EnergyLedgerService] = None

def get_energy_ledger() -> EnergyLedgerService:
    global _service
    if _service is None:
        _service = EnergyLedgerService()
    return _service
