"""
Wallet Service — Component 3

Manages the cached balance snapshot in the wallets table.

SOURCE OF TRUTH for balance:
    SELECT SUM(delta_points) FROM energy_ledger WHERE user_id = :uid

wallets.cached_balance is a performance snapshot — reconciled every 5 min.
available_balance = cached_balance - reserved_balance

Key operations:
    get_cached_balance()    O(1) read from snapshot
    get_authoritative_balance()  O(N) SUM from ledger — reconciliation only
    credit_cache()          atomically add to cached_balance
    debit_cache()           atomically subtract from cached_balance
    reconcile()             compare snapshot vs SUM, auto-correct drift
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


@dataclass
class WalletBalance:
    user_id: str
    cached_balance: Decimal
    reserved_balance: Decimal
    available_balance: Decimal          # cached - reserved
    lifetime_purchased: Decimal
    last_reconciled_at: Optional[object]


@dataclass
class ReconciliationResult:
    user_id: str
    computed_balance: Decimal           # SUM from energy_ledger
    cached_balance_before: Decimal
    delta: Decimal                      # computed - cached (drift)
    corrected: bool                     # True if auto-correction was applied


class InsufficientBalanceError(Exception):
    """Raised when a debit would exceed available balance."""
    def __init__(self, user_id: str, required: Decimal, available: Decimal):
        self.user_id = user_id
        self.required = required
        self.available = available
        super().__init__(
            f"Insufficient balance for user={user_id}: "
            f"required={required} available={available}"
        )


class WalletService:

    async def get_or_create(self, db: AsyncSession, user_id: str,
                            org_id: Optional[int] = None) -> WalletBalance:
        """Get wallet, creating it if it doesn't exist."""
        from database.models import Wallet

        result = await db.execute(
            select(Wallet).where(Wallet.user_id == user_id)
        )
        row = result.scalar_one_or_none()

        if row is None:
            # Upsert — safe for concurrent calls
            stmt = (
                pg_insert(Wallet)
                .values(user_id=user_id, org_id=org_id,
                        cached_balance=Decimal("0"), reserved_balance=Decimal("0"),
                        lifetime_purchased=Decimal("0"), version=0)
                .on_conflict_do_nothing(index_elements=["user_id"])
                .returning(Wallet.id)
            )
            await db.execute(stmt)
            await db.flush()
            result = await db.execute(select(Wallet).where(Wallet.user_id == user_id))
            row = result.scalar_one()

        return self._to_balance(row)

    async def get_cached_balance(self, db: AsyncSession, user_id: str) -> WalletBalance:
        """Fast O(1) cached balance read. Creates wallet if missing."""
        return await self.get_or_create(db, user_id)

    async def credit_cache(self, db: AsyncSession, user_id: str,
                           amount: Decimal, org_id: Optional[int] = None) -> WalletBalance:
        """Atomically add to cached_balance and lifetime_purchased."""
        from database.models import Wallet

        await self.get_or_create(db, user_id, org_id)
        await db.execute(
            update(Wallet)
            .where(Wallet.user_id == user_id)
            .values(
                cached_balance=Wallet.cached_balance + amount,
                lifetime_purchased=Wallet.lifetime_purchased + amount,
                version=Wallet.version + 1,
            )
        )
        await db.flush()
        return await self.get_cached_balance(db, user_id)

    async def debit_cache(self, db: AsyncSession, user_id: str,
                          amount: Decimal, check_available: bool = True) -> WalletBalance:
        """
        Atomically subtract from cached_balance.
        Raises InsufficientBalanceError if amount > available_balance.
        """
        from database.models import Wallet

        wallet = await self.get_or_create(db, user_id)
        if check_available and amount > wallet.available_balance:
            raise InsufficientBalanceError(user_id, amount, wallet.available_balance)

        stmt = update(Wallet).where(Wallet.user_id == user_id)
        if check_available:
            stmt = stmt.where(Wallet.cached_balance - Wallet.reserved_balance >= amount)
            
        stmt = stmt.values(
            cached_balance=Wallet.cached_balance - amount,
            version=Wallet.version + 1,
        )
        
        result = await db.execute(stmt)
        if result.rowcount == 0 and check_available:
            # Atomic update failed due to the constraint, meaning insufficient funds concurrently
            current = await self.get_or_create(db, user_id)
            raise InsufficientBalanceError(user_id, amount, current.available_balance)
            
        await db.flush()
        return await self.get_cached_balance(db, user_id)

    async def add_reservation(self, db: AsyncSession, user_id: str,
                              amount: Decimal) -> WalletBalance:
        """Increase reserved_balance when a reservation is created."""
        from database.models import Wallet
        await self.get_or_create(db, user_id)
        await db.execute(
            update(Wallet)
            .where(Wallet.user_id == user_id)
            .values(reserved_balance=Wallet.reserved_balance + amount)
        )
        await db.flush()
        return await self.get_cached_balance(db, user_id)

    async def release_reservation(self, db: AsyncSession, user_id: str,
                                  amount: Decimal) -> WalletBalance:
        """Decrease reserved_balance when a reservation is finalized/expired."""
        from database.models import Wallet
        await db.execute(
            update(Wallet)
            .where(Wallet.user_id == user_id)
            .values(
                reserved_balance=Wallet.reserved_balance - amount,
                version=Wallet.version + 1,
            )
        )
        await db.flush()
        return await self.get_cached_balance(db, user_id)

    async def reconcile(self, db: AsyncSession, user_id: str,
                        auto_correct: bool = True) -> ReconciliationResult:
        """
        Compare cached_balance against SUM(energy_ledger.delta_points).
        If drift > 0 and auto_correct=True, overwrites cached_balance with
        the authoritative computed value and logs the discrepancy.

        LEDGER-4 FIX: Also recalculates reserved_balance from active
        EnergyReservation rows so available_balance cannot go negative
        after reconcile() runs concurrently with active in-flight reservations.
        """
        from database.models import Wallet, EnergyReservation
        from services.energy_ledger import get_energy_ledger
        from datetime import datetime, timezone
        from sqlalchemy import func

        computed = await get_energy_ledger().get_authoritative_balance(db, user_id)
        wallet = await self.get_or_create(db, user_id)
        cached = wallet.cached_balance
        delta = computed - cached

        # LEDGER-4 FIX: Compute authoritative reserved_balance from live active reservations
        res_result = await db.execute(
            select(func.coalesce(func.sum(EnergyReservation.estimated_points), 0))
            .where(
                EnergyReservation.user_id == user_id,
                EnergyReservation.status.in_(["active", "finalizing"]),
            )
        )
        authoritative_reserved = Decimal(str(res_result.scalar_one()))

        corrected = False
        if auto_correct and (abs(delta) > Decimal("0.000001")
                             or authoritative_reserved != wallet.reserved_balance):
            await db.execute(
                update(Wallet)
                .where(Wallet.user_id == user_id)
                .values(
                    cached_balance=computed,
                    reserved_balance=authoritative_reserved,  # LEDGER-4: authoritative
                    reconciliation_delta=delta,
                    last_reconciled_at=datetime.now(timezone.utc),
                    version=Wallet.version + 1,
                )
            )
            await db.flush()
            corrected = True
            logger.warning(
                "Wallet reconciliation: user=%s drift=%s (computed=%s cached=%s) "
                "reserved_drift=%s (authoritative=%s cached=%s) — auto-corrected",
                user_id, delta, computed, cached,
                authoritative_reserved - wallet.reserved_balance,
                authoritative_reserved, wallet.reserved_balance,
            )
        else:
            await db.execute(
                update(Wallet)
                .where(Wallet.user_id == user_id)
                .values(
                    last_reconciled_at=datetime.now(timezone.utc),
                    reconciliation_delta=delta,
                )
            )
            await db.flush()

        return ReconciliationResult(
            user_id=user_id,
            computed_balance=computed,
            cached_balance_before=cached,
            delta=delta,
            corrected=corrected,
        )

    @staticmethod
    def _to_balance(row) -> WalletBalance:
        cached = Decimal(str(row.cached_balance))
        reserved = Decimal(str(row.reserved_balance))
        return WalletBalance(
            user_id=row.user_id,
            cached_balance=cached,
            reserved_balance=reserved,
            available_balance=max(Decimal("0"), cached - reserved),
            lifetime_purchased=Decimal(str(row.lifetime_purchased)),
            last_reconciled_at=row.last_reconciled_at,
        )


_service: Optional[WalletService] = None

def get_wallet_service() -> WalletService:
    global _service
    if _service is None:
        _service = WalletService()
    return _service
