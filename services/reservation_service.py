"""
Reservation Service — Component 4

Hold/release pattern for long-running LLM inference.

Prevents overspending when multiple streaming requests run concurrently.

Flow:
    1. RESERVE  — lock estimated_max_points BEFORE calling the model
    2. FINALIZE — write actual debit, release unused reservation delta
    3. EXPIRE   — background job auto-releases stale reservations (>5 min)

available_balance = wallet.cached_balance - wallet.reserved_balance

Security fixes applied:
  - LEDGER-1: SELECT FOR UPDATE on wallet row inside reserve() eliminates TOCTOU
  - LEDGER-2: CAS status transition (active→finalizing) in finalize() and
              expire_stale() prevents double-release on concurrent execution
  - LEDGER-3: savepoint wraps all finalize() steps atomically
  - LEDGER-6: expires_at computed with func.now() (DB clock), not app clock,
              to prevent clock-drift races across workers
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from services.wallet_service import InsufficientBalanceError, get_wallet_service

logger = logging.getLogger(__name__)

RESERVATION_TTL_SECONDS = int(__import__("os").getenv("RESERVATION_TTL_SECONDS", "300"))


@dataclass
class ReservationResult:
    reservation_id: int
    user_id: str
    estimated_points: Decimal
    available_after: Decimal
    expires_at: datetime


@dataclass
class FinalizeResult:
    reservation_id: int
    user_id: str
    estimated_points: Decimal
    actual_points: Decimal
    released_points: Decimal
    energy_entry_id: Optional[int]


class ReservationService:

    async def reserve(
        self,
        db: AsyncSession,
        user_id: str,
        request_id: str,
        estimated_points: Decimal,
        org_id: Optional[int] = None,
    ) -> ReservationResult:
        """
        Lock estimated_points in the wallet before calling the model.
        Raises InsufficientBalanceError if available_balance < estimated_points.
        Raises ValueError if a reservation for this request_id already exists.

        LEDGER-1 FIX: Uses SELECT FOR UPDATE on the wallet row to make the
        read-check-increment cycle atomic, preventing TOCTOU races under
        concurrent requests for the same user.
        """
        from database.models import EnergyReservation, Wallet

        wallet_svc = get_wallet_service()

        # LEDGER-1 FIX: Lock the wallet row before reading the balance.
        # This serialises concurrent reserve() calls for the same user.
        result = await db.execute(
            select(Wallet)
            .where(Wallet.user_id == user_id)
            .with_for_update()               # ← pessimistic row lock
        )
        row = result.scalar_one_or_none()

        if row is None:
            # Wallet doesn't exist yet — create then retry with lock
            await wallet_svc.get_or_create(db, user_id, org_id)
            result = await db.execute(
                select(Wallet).where(Wallet.user_id == user_id).with_for_update()
            )
            row = result.scalar_one()

        cached  = Decimal(str(row.cached_balance))
        reserved = Decimal(str(row.reserved_balance))
        available = max(Decimal("0"), cached - reserved)

        if estimated_points > available:
            raise InsufficientBalanceError(user_id, estimated_points, available)

        # LEDGER-6 FIX: Use DB-side NOW() so expiry is consistent across workers
        # even when application clocks drift.
        reservation = EnergyReservation(
            user_id=user_id,
            org_id=org_id,
            request_id=request_id,
            estimated_points=estimated_points,
            status="active",
            # expires_at set below via DB function after flush
        )
        db.add(reservation)

        # Atomically increase reserved_balance (within the locked transaction)
        await wallet_svc.add_reservation(db, user_id, estimated_points)
        await db.flush()

        # Back-fill expires_at using DB clock to avoid worker clock drift (LEDGER-6)
        await db.execute(
            update(EnergyReservation)
            .where(EnergyReservation.id == reservation.id)
            .values(expires_at=func.now() + timedelta(seconds=RESERVATION_TTL_SECONDS))
        )
        await db.flush()

        # Re-read for accurate expires_at and available_balance
        await db.refresh(reservation)
        updated_wallet = await wallet_svc.get_cached_balance(db, user_id)

        expires_at = reservation.expires_at or (
            datetime.now(timezone.utc) + timedelta(seconds=RESERVATION_TTL_SECONDS)
        )

        logger.info(
            "Reservation created: id=%d user=%s request=%s pts=%s expires=%s",
            reservation.id, user_id, request_id, estimated_points,
            expires_at.isoformat() if hasattr(expires_at, "isoformat") else expires_at,
        )

        return ReservationResult(
            reservation_id=reservation.id,
            user_id=user_id,
            estimated_points=estimated_points,
            available_after=updated_wallet.available_balance,
            expires_at=expires_at,
        )

    async def finalize(
        self,
        db: AsyncSession,
        reservation_id: int,
        actual_points: Decimal,
        client_request_id: str,
    ) -> FinalizeResult:
        """
        Settle the actual cost and release unused reservation.

        LEDGER-2 FIX: Atomic CAS status transition active→finalizing prevents
        double-release when expire_stale() and finalize() run concurrently.

        LEDGER-3 FIX: All steps wrapped in a savepoint so partial failures
        don't leave the wallet released but the reservation still active.

        Steps:
          1. CAS: active → finalizing  (only ONE caller wins)
          2. Write energy_ledger debit for actual_points
          3. Release reserved_balance
          4. Mark reservation finalized
        """
        from database.models import EnergyReservation
        from services.energy_ledger import DebitRequest, get_energy_ledger, REASON_RESERVATION

        # LEDGER-2 FIX: Atomic compare-and-swap via UPDATE WHERE status='active'.
        # If another caller (expire_stale) already transitioned this row,
        # rowcount=0 and we abort safely — no double-release.
        cas_result = await db.execute(
            update(EnergyReservation)
            .where(
                EnergyReservation.id == reservation_id,
                EnergyReservation.status == "active",    # CAS guard
            )
            .values(status="finalizing")                 # atomic status gate
            .returning(
                EnergyReservation.id,
                EnergyReservation.user_id,
                EnergyReservation.org_id,
                EnergyReservation.estimated_points,
            )
        )
        row = cas_result.fetchone()
        if row is None:
            logger.warning(
                "finalize: reservation id=%d not in 'active' state (already finalized/expired?)",
                reservation_id,
            )
            raise ValueError(
                f"Reservation id={reservation_id} is not active — "
                "already finalized, expired, or claimed by another caller."
            )

        res_user_id     = row.user_id
        res_org_id      = row.org_id
        res_estimated   = Decimal(str(row.estimated_points))
        released_points = res_estimated - actual_points

        # LEDGER-3 FIX: Wrap steps 2-4 in a savepoint so any failure rolls back
        # only this unit of work without losing the CAS status gate above.
        async with db.begin_nested():  # SAVEPOINT
            # Step 2: Write actual energy debit
            energy_entry = None
            if actual_points > 0:
                idem_key = f"{res_user_id}:{client_request_id}"
                entry = await get_energy_ledger().debit(
                    db,
                    DebitRequest(
                        user_id=res_user_id,
                        delta_points=actual_points,
                        reason=REASON_RESERVATION,
                        idempotency_key=idem_key,
                        description=f"Inference cost — reservation id={reservation_id}",
                        org_id=res_org_id,
                        related_request_id=client_request_id,
                        reservation_id=reservation_id,
                    ),
                )
                energy_entry = entry.id

            # Step 3: Release reserved_balance
            wallet_svc = get_wallet_service()
            await wallet_svc.release_reservation(db, res_user_id, res_estimated)

            # If actual < estimated, refund the unused delta to cached_balance
            if released_points > 0:
                await wallet_svc.credit_cache(db, res_user_id, released_points)

            # Step 4: Mark finalized (CAS from finalizing → finalized)
            await db.execute(
                update(EnergyReservation)
                .where(EnergyReservation.id == reservation_id)
                .values(
                    status="finalized",
                    actual_points=actual_points,
                    released_points=released_points,
                    finalized_at=func.now(),
                )
            )

        logger.info(
            "Reservation finalized: id=%d user=%s estimated=%s actual=%s released=%s",
            reservation_id, res_user_id, res_estimated, actual_points, released_points,
        )

        return FinalizeResult(
            reservation_id=reservation_id,
            user_id=res_user_id,
            estimated_points=res_estimated,
            actual_points=actual_points,
            released_points=released_points,
            energy_entry_id=energy_entry,
        )

    async def cancel(self, db: AsyncSession, reservation_id: int) -> None:
        """Cancel an active reservation and release the hold.
        LEDGER-2 FIX: CAS prevents double-release if cancel races with expiry."""
        from database.models import EnergyReservation

        cas_result = await db.execute(
            update(EnergyReservation)
            .where(
                EnergyReservation.id == reservation_id,
                EnergyReservation.status == "active",
            )
            .values(status="finalizing")
            .returning(EnergyReservation.user_id, EnergyReservation.estimated_points)
        )
        row = cas_result.fetchone()
        if row is None:
            return  # already cancelled/finalized/expired

        await get_wallet_service().release_reservation(
            db, row.user_id, Decimal(str(row.estimated_points))
        )
        await db.execute(
            update(EnergyReservation)
            .where(EnergyReservation.id == reservation_id)
            .values(status="cancelled", finalized_at=func.now())
        )
        await db.flush()
        logger.info("Reservation cancelled: id=%d user=%s", reservation_id, row.user_id)

    async def expire_stale(self, db: AsyncSession) -> int:
        """
        Background job: expire reservations older than their TTL.
        Returns count of expired reservations.
        Called every 2 minutes by the scheduler.

        LEDGER-2 FIX: CAS transition active→finalizing ensures only ONE caller
        (this job or finalize()) processes any given reservation.
        LEDGER-6 FIX: Comparison uses DB func.now() not application clock.
        """
        from database.models import EnergyReservation
        from sqlalchemy import and_

        # Fetch rows that LOOK stale (no lock yet — just a candidate scan)
        result = await db.execute(
            select(EnergyReservation).where(
                and_(
                    EnergyReservation.status == "active",
                    EnergyReservation.expires_at < func.now(),  # LEDGER-6: DB clock
                )
            )
        )
        stale = result.scalars().all()

        count = 0
        for res in stale:
            try:
                # LEDGER-2 FIX: CAS — only proceed if WE won the race
                cas_result = await db.execute(
                    update(EnergyReservation)
                    .where(
                        EnergyReservation.id == res.id,
                        EnergyReservation.status == "active",  # CAS guard
                    )
                    .values(status="finalizing")
                    .returning(EnergyReservation.id)
                )
                won = cas_result.scalar_one_or_none()
                if won is None:
                    # Another caller already transitioned this row — skip safely
                    continue

                await get_wallet_service().release_reservation(
                    db, res.user_id, Decimal(str(res.estimated_points))
                )
                await db.execute(
                    update(EnergyReservation)
                    .where(EnergyReservation.id == res.id)
                    .values(status="expired", finalized_at=func.now())
                )
                count += 1
                logger.warning(
                    "Reservation expired: id=%d user=%s pts=%s",
                    res.id, res.user_id, res.estimated_points,
                )
            except Exception as exc:
                logger.error("Failed to expire reservation id=%d: %s", res.id, exc)

        if count:
            await db.flush()
        return count


_service: Optional[ReservationService] = None

def get_reservation_service() -> ReservationService:
    global _service
    if _service is None:
        _service = ReservationService()
    return _service
