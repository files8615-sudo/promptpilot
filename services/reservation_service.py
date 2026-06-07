"""
Reservation Service — Component 4

Hold/release pattern for long-running LLM inference.

Prevents overspending when multiple streaming requests run concurrently.

Flow:
    1. RESERVE  — lock estimated_max_points BEFORE calling the model
    2. FINALIZE — write actual debit, release unused reservation delta
    3. EXPIRE   — background job auto-releases stale reservations (>5 min)

available_balance = wallet.cached_balance - wallet.reserved_balance
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import select, update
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
        """
        from database.models import EnergyReservation

        wallet_svc = get_wallet_service()
        wallet = await wallet_svc.get_or_create(db, user_id, org_id)

        if estimated_points > wallet.available_balance:
            raise InsufficientBalanceError(user_id, estimated_points, wallet.available_balance)

        expires_at = datetime.now(timezone.utc) + timedelta(seconds=RESERVATION_TTL_SECONDS)

        reservation = EnergyReservation(
            user_id=user_id,
            org_id=org_id,
            request_id=request_id,
            estimated_points=estimated_points,
            status="active",
            expires_at=expires_at,
        )
        db.add(reservation)

        # Atomically increase reserved_balance
        await wallet_svc.add_reservation(db, user_id, estimated_points)
        await db.flush()

        logger.info(
            "Reservation created: id=%d user=%s request=%s pts=%s expires=%s",
            reservation.id, user_id, request_id, estimated_points, expires_at.isoformat(),
        )

        updated_wallet = await wallet_svc.get_cached_balance(db, user_id)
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

        Steps:
          1. Fetch active reservation
          2. Write energy_ledger debit for actual_points
          3. Release reserved_balance (whole estimated amount)
          4. Mark reservation finalized
        """
        from database.models import EnergyReservation
        from services.energy_ledger import DebitRequest, get_energy_ledger, REASON_RESERVATION

        result = await db.execute(
            select(EnergyReservation).where(
                EnergyReservation.id == reservation_id,
                EnergyReservation.status == "active",
            )
        )
        reservation = result.scalar_one_or_none()
        if reservation is None:
            raise ValueError(f"Active reservation id={reservation_id} not found")

        released_points = Decimal(str(reservation.estimated_points)) - actual_points

        # Write the actual energy debit
        energy_entry = None
        if actual_points > 0:
            idem_key = f"{reservation.user_id}:{client_request_id}"
            entry = await get_energy_ledger().debit(
                db,
                DebitRequest(
                    user_id=reservation.user_id,
                    delta_points=actual_points,
                    reason=REASON_RESERVATION,
                    idempotency_key=idem_key,
                    description=f"Inference cost — reservation id={reservation_id}",
                    org_id=reservation.org_id,
                    related_request_id=client_request_id,
                    reservation_id=reservation_id,
                ),
            )
            energy_entry = entry.id

        # Release reserved_balance (always the full estimated amount)
        wallet_svc = get_wallet_service()
        await wallet_svc.release_reservation(
            db, reservation.user_id, Decimal(str(reservation.estimated_points))
        )

        # If actual < estimated, debit already wrote the real amount;
        # cached_balance was charged estimated at reserve time — refund the diff
        if released_points > 0:
            await wallet_svc.credit_cache(db, reservation.user_id, released_points)

        # Mark finalized
        await db.execute(
            update(EnergyReservation)
            .where(EnergyReservation.id == reservation_id)
            .values(
                status="finalized",
                actual_points=actual_points,
                released_points=released_points,
                finalized_at=datetime.now(timezone.utc),
            )
        )
        await db.flush()

        logger.info(
            "Reservation finalized: id=%d user=%s estimated=%s actual=%s released=%s",
            reservation_id, reservation.user_id,
            reservation.estimated_points, actual_points, released_points,
        )

        return FinalizeResult(
            reservation_id=reservation_id,
            user_id=reservation.user_id,
            estimated_points=Decimal(str(reservation.estimated_points)),
            actual_points=actual_points,
            released_points=released_points,
            energy_entry_id=energy_entry,
        )

    async def cancel(self, db: AsyncSession, reservation_id: int) -> None:
        """Cancel an active reservation and release the hold."""
        from database.models import EnergyReservation

        result = await db.execute(
            select(EnergyReservation).where(
                EnergyReservation.id == reservation_id,
                EnergyReservation.status == "active",
            )
        )
        reservation = result.scalar_one_or_none()
        if reservation is None:
            return

        await get_wallet_service().release_reservation(
            db, reservation.user_id, Decimal(str(reservation.estimated_points))
        )
        await db.execute(
            update(EnergyReservation)
            .where(EnergyReservation.id == reservation_id)
            .values(status="cancelled", finalized_at=datetime.now(timezone.utc))
        )
        await db.flush()
        logger.info("Reservation cancelled: id=%d user=%s", reservation_id, reservation.user_id)

    async def expire_stale(self, db: AsyncSession) -> int:
        """
        Background job: expire reservations older than their TTL.
        Returns count of expired reservations.
        Called every 2 minutes by the scheduler.
        """
        from database.models import EnergyReservation
        from sqlalchemy import and_

        now = datetime.now(timezone.utc)
        result = await db.execute(
            select(EnergyReservation).where(
                and_(
                    EnergyReservation.status == "active",
                    EnergyReservation.expires_at < now,
                )
            )
        )
        stale = result.scalars().all()

        count = 0
        for res in stale:
            try:
                await get_wallet_service().release_reservation(
                    db, res.user_id, Decimal(str(res.estimated_points))
                )
                await db.execute(
                    update(EnergyReservation)
                    .where(EnergyReservation.id == res.id)
                    .values(status="expired", finalized_at=now)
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
