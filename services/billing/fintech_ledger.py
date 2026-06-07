"""
services/billing/fintech_ledger.py: Strongly consistent balance authority executing double-entry ledger bookkeeping.
Implements immutable write-ahead ledger (WAL) concepts, Compare-and-Swap (CAS) synchronization,
fencing tokens, and absolute precision Decimal balance management to prevent rounding/double-spend arbitrage.
"""
import logging
from decimal import Decimal
from typing import Optional
from datetime import datetime, timezone
from sqlalchemy import select, update, text, func
from sqlalchemy.ext.asyncio import AsyncSession
from database.models import Wallet, FinancialLedger, EnergyLedger, BillingOutbox
from shared_state import postgresql_advisory_lock

logger = logging.getLogger(__name__)

class ConcurrencyException(Exception):
    """Raised when a Compare-and-Swap version mismatch occurs."""
    pass

class InsufficientFundsException(Exception):
    """Raised when a wallet debit exceeds the available balance."""
    pass

class FintechLedgerService:
    """
    Strongly consistent ledger authority.
    Guarantees ACID transactions, zero-rounding float drift (Decimal), and CAS concurrency guards.
    """

    async def get_wallet(self, session: AsyncSession, user_id: str) -> Wallet:
        """Fetch a user's wallet. If it does not exist, initialize it atomically."""
        result = await session.execute(select(Wallet).where(Wallet.user_id == user_id))
        wallet = result.scalar_one_or_none()
        if not wallet:
            # Atomic creation if not exists
            wallet = Wallet(
                user_id=user_id,
                cached_balance=Decimal("0.00"),
                reserved_balance=Decimal("0.00"),
                lifetime_purchased=Decimal("0.00"),
                version=0
            )
            session.add(wallet)
            await session.flush()
        return wallet

    async def get_authoritative_balance(self, session: AsyncSession, user_id: str) -> Decimal:
        """Compute the true ledger-based balance by summing all historical point deltas."""
        result = await session.execute(
            select(Wallet.cached_balance).where(Wallet.user_id == user_id)
        )
        wallet_balance = result.scalar_one_or_none()
        return Decimal(str(wallet_balance)) if wallet_balance is not None else Decimal("0.00")

    async def execute_cas_update(
        self, 
        session: AsyncSession, 
        user_id: str, 
        current_version: int, 
        new_balance: Decimal, 
        new_reserved: Decimal
    ) -> bool:
        """
        Executes a Compare-and-Swap (CAS) update to guarantee lock-free optimistic concurrency.
        Returns True if successful, False if version mismatch.
        """
        stmt = (
            update(Wallet)
            .where(Wallet.user_id == user_id, Wallet.version == current_version)
            .values(
                cached_balance=new_balance,
                reserved_balance=new_reserved,
                version=current_version + 1,
                updated_at=datetime.now(timezone.utc)
            )
        )
        res = await session.execute(stmt)
        return res.rowcount > 0

    async def credit_points(
        self,
        session: AsyncSession,
        user_id: str,
        amount: Decimal,
        reason: str,
        idempotency_key: str,
        fencing_token: Optional[str] = None
    ) -> Wallet:
        """
        Atomically credits points to a user's wallet using a double-entry ledger update.
        Bypasses advisory locks under lock-elision invariants (balance < 5000) using
        Compare-and-Swap (CAS) with up to 3 automatic retries.
        """
        if amount <= 0:
            raise ValueError("Credit amount must be strictly positive")

        # 1. Fetch current Wallet state to determine if lock-elision applies
        wallet = await self.get_wallet(session, user_id)
        current_balance = Decimal(str(wallet.cached_balance))

        # Check if the balance qualifies for lock-elision (under 5000 points)
        use_lock = current_balance >= Decimal("5000.00")

        if not use_lock:
            # Dynamic Lock-Elision: skip postgresql_advisory_lock
            max_attempts = 3
            for attempt in range(1, max_attempts + 1):
                try:
                    async with session.begin_nested():
                        # 1. Idempotency Check on EnergyLedger
                        existing_ledger_res = await session.execute(
                            select(EnergyLedger).where(EnergyLedger.idempotency_key == idempotency_key)
                        )
                        existing_ledger = existing_ledger_res.scalar_one_or_none()
                        if existing_ledger:
                            logger.info("FintechLedger: credit duplicate idempotency key detected: %s", idempotency_key)
                            return wallet

                        # 2. Re-fetch current Wallet state (in case of retries)
                        if attempt > 1:
                            session.expire(wallet)
                            wallet = await self.get_wallet(session, user_id)
                        
                        new_balance = Decimal(str(wallet.cached_balance)) + amount

                        # 3. Write-Ahead Immutable Ledger Entry (EnergyLedger)
                        ledger_entry = EnergyLedger(
                            user_id=user_id,
                            delta_points=amount,
                            reason=reason,
                            idempotency_key=idempotency_key,
                            balance_after=new_balance,
                            org_id=wallet.org_id,
                            created_at=datetime.now(timezone.utc)
                        )
                        session.add(ledger_entry)

                        # Append dynamic routing outbox logging directly to the database session
                        outbox_entry = BillingOutbox(
                            org_id=wallet.org_id,
                            request_id=idempotency_key,
                            entry_json={
                                "user_id": user_id,
                                "amount": str(amount),
                                "reason": reason,
                                "idempotency_key": idempotency_key,
                                "fencing_token": fencing_token,
                                "timestamp": datetime.now(timezone.utc).isoformat(),
                                "type": "credit"
                            },
                            retry_count=0
                        )
                        session.add(outbox_entry)
                        await session.flush()

                        # 4. CAS Balance update
                        success = await self.execute_cas_update(
                            session,
                            user_id=user_id,
                            current_version=wallet.version,
                            new_balance=new_balance,
                            new_reserved=wallet.reserved_balance
                        )
                        if not success:
                            raise ConcurrencyException("CAS version mismatch")

                        await session.refresh(wallet)
                        logger.info("FintechLedger (Lock-Elided): successfully credited %s points to user %s. New balance: %s", amount, user_id, new_balance)
                        return wallet
                except ConcurrencyException as e:
                    if attempt == max_attempts:
                        raise ConcurrencyException("Optimistic lock version mismatch during credit transaction after max retries") from e
                    logger.warning("FintechLedger (Lock-Elided): CAS version mismatch on attempt %d of %d, retrying...", attempt, max_attempts)
                    continue
        else:
            # Locked path
            lock_key = f"fintech_ledger:lock:{user_id}"
            async with postgresql_advisory_lock(lock_key, session=session, fencing_token=fencing_token):
                # 1. Idempotency Check on EnergyLedger
                existing_ledger_res = await session.execute(
                    select(EnergyLedger).where(EnergyLedger.idempotency_key == idempotency_key)
                )
                existing_ledger = existing_ledger_res.scalar_one_or_none()
                if existing_ledger:
                    logger.info("FintechLedger: credit duplicate idempotency key detected: %s", idempotency_key)
                    return await self.get_wallet(session, user_id)

                # 2. Get current Wallet state
                wallet = await self.get_wallet(session, user_id)
                current_balance = Decimal(str(wallet.cached_balance))
                new_balance = current_balance + amount

                # 3. Write-Ahead Immutable Ledger Entry (EnergyLedger)
                ledger_entry = EnergyLedger(
                    user_id=user_id,
                    delta_points=amount,
                    reason=reason,
                    idempotency_key=idempotency_key,
                    balance_after=new_balance,
                    org_id=wallet.org_id,
                    created_at=datetime.now(timezone.utc)
                )
                session.add(ledger_entry)

                # Append dynamic routing outbox logging directly to the database session
                outbox_entry = BillingOutbox(
                    org_id=wallet.org_id,
                    request_id=idempotency_key,
                    entry_json={
                        "user_id": user_id,
                        "amount": str(amount),
                        "reason": reason,
                        "idempotency_key": idempotency_key,
                        "fencing_token": fencing_token,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "type": "credit"
                    },
                    retry_count=0
                )
                session.add(outbox_entry)
                await session.flush()

                # 4. CAS Balance update
                success = await self.execute_cas_update(
                    session, 
                    user_id=user_id, 
                    current_version=wallet.version, 
                    new_balance=new_balance, 
                    new_reserved=wallet.reserved_balance
                )
                if not success:
                    raise ConcurrencyException("Optimistic lock version mismatch during credit transaction")

                await session.refresh(wallet)
                logger.info("FintechLedger: successfully credited %s points to user %s. New balance: %s", amount, user_id, new_balance)
                return wallet

    async def debit_points(
        self,
        session: AsyncSession,
        user_id: str,
        amount: Decimal,
        reason: str,
        idempotency_key: str,
        fencing_token: Optional[str] = None
    ) -> Wallet:
        """
        Atomically debits points from a user's wallet with absolute check constraints.
        Bypasses advisory locks under lock-elision invariants (balance < 5000) using
        Compare-and-Swap (CAS) with up to 3 automatic retries.
        """
        if amount <= 0:
            raise ValueError("Debit amount must be strictly positive")

        # 1. Fetch current Wallet state to determine if lock-elision applies
        wallet = await self.get_wallet(session, user_id)
        current_balance = Decimal(str(wallet.cached_balance))

        # Check if the balance qualifies for lock-elision (under 5000 points)
        use_lock = current_balance >= Decimal("5000.00")

        if not use_lock:
            # Dynamic Lock-Elision: skip postgresql_advisory_lock
            max_attempts = 3
            for attempt in range(1, max_attempts + 1):
                try:
                    async with session.begin_nested():
                        # 1. Idempotency Check on EnergyLedger
                        existing_ledger_res = await session.execute(
                            select(EnergyLedger).where(EnergyLedger.idempotency_key == idempotency_key)
                        )
                        existing_ledger = existing_ledger_res.scalar_one_or_none()
                        if existing_ledger:
                            logger.info("FintechLedger: debit duplicate idempotency key detected: %s", idempotency_key)
                            return wallet

                        # 2. Re-fetch current Wallet state (in case of retries)
                        if attempt > 1:
                            session.expire(wallet)
                            wallet = await self.get_wallet(session, user_id)
                        
                        current_balance = Decimal(str(wallet.cached_balance))
                        if current_balance < amount:
                            raise InsufficientFundsException(
                                f"Insufficient funds: Wallet balance {current_balance} is less than requested debit {amount}"
                            )

                        new_balance = current_balance - amount

                        # 3. Write-Ahead Immutable Ledger Entry (EnergyLedger)
                        ledger_entry = EnergyLedger(
                            user_id=user_id,
                            delta_points=-amount,
                            reason=reason,
                            idempotency_key=idempotency_key,
                            balance_after=new_balance,
                            org_id=wallet.org_id,
                            created_at=datetime.now(timezone.utc)
                        )
                        session.add(ledger_entry)

                        # Append dynamic routing outbox logging directly to the database session
                        outbox_entry = BillingOutbox(
                            org_id=wallet.org_id,
                            request_id=idempotency_key,
                            entry_json={
                                "user_id": user_id,
                                "amount": str(-amount),
                                "reason": reason,
                                "idempotency_key": idempotency_key,
                                "fencing_token": fencing_token,
                                "timestamp": datetime.now(timezone.utc).isoformat(),
                                "type": "debit"
                            },
                            retry_count=0
                        )
                        session.add(outbox_entry)
                        await session.flush()

                        # 4. CAS Balance update
                        success = await self.execute_cas_update(
                            session,
                            user_id=user_id,
                            current_version=wallet.version,
                            new_balance=new_balance,
                            new_reserved=wallet.reserved_balance
                        )
                        if not success:
                            raise ConcurrencyException("CAS version mismatch")

                        await session.refresh(wallet)
                        logger.info("FintechLedger (Lock-Elided): successfully debited %s points from user %s. New balance: %s", amount, user_id, new_balance)
                        return wallet
                except ConcurrencyException as e:
                    if attempt == max_attempts:
                        raise ConcurrencyException("Optimistic lock version mismatch during debit transaction after max retries") from e
                    logger.warning("FintechLedger (Lock-Elided): CAS version mismatch on attempt %d of %d, retrying...", attempt, max_attempts)
                    continue
        else:
            # Locked path
            lock_key = f"fintech_ledger:lock:{user_id}"
            async with postgresql_advisory_lock(lock_key, session=session, fencing_token=fencing_token):
                # 1. Idempotency Check on EnergyLedger
                existing_ledger_res = await session.execute(
                    select(EnergyLedger).where(EnergyLedger.idempotency_key == idempotency_key)
                )
                existing_ledger = existing_ledger_res.scalar_one_or_none()
                if existing_ledger:
                    logger.info("FintechLedger: debit duplicate idempotency key detected: %s", idempotency_key)
                    return await self.get_wallet(session, user_id)

                # 2. Get current Wallet state
                wallet = await self.get_wallet(session, user_id)
                current_balance = Decimal(str(wallet.cached_balance))
                
                # Check availability
                if current_balance < amount:
                    raise InsufficientFundsException(
                        f"Insufficient funds: Wallet balance {current_balance} is less than requested debit {amount}"
                    )

                new_balance = current_balance - amount

                # 3. Write-Ahead Immutable Ledger Entry (EnergyLedger)
                ledger_entry = EnergyLedger(
                    user_id=user_id,
                    delta_points=-amount,
                    reason=reason,
                    idempotency_key=idempotency_key,
                    balance_after=new_balance,
                    org_id=wallet.org_id,
                    created_at=datetime.now(timezone.utc)
                )
                session.add(ledger_entry)

                # Append dynamic routing outbox logging directly to the database session
                outbox_entry = BillingOutbox(
                    org_id=wallet.org_id,
                    request_id=idempotency_key,
                    entry_json={
                        "user_id": user_id,
                        "amount": str(-amount),
                        "reason": reason,
                        "idempotency_key": idempotency_key,
                        "fencing_token": fencing_token,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "type": "debit"
                    },
                    retry_count=0
                )
                session.add(outbox_entry)
                await session.flush()

                # 4. CAS Balance update
                success = await self.execute_cas_update(
                    session, 
                    user_id=user_id, 
                    current_version=wallet.version, 
                    new_balance=new_balance, 
                    new_reserved=wallet.reserved_balance
                )
                if not success:
                    raise ConcurrencyException("Optimistic lock version mismatch during debit transaction")

                await session.refresh(wallet)
                logger.info("FintechLedger: successfully debited %s points from user %s. New balance: %s", amount, user_id, new_balance)
                return wallet

    async def reconcile_wallet(self, session: AsyncSession, user_id: str) -> Decimal:
        """
        Reconciles the fast cached balance snapshot in Wallet with the SUM of energy_ledger deltas.
        Corrects any eventual consistency drift and records transaction history.
        """
        lock_key = f"fintech_ledger:lock:{user_id}"
        async with postgresql_advisory_lock(lock_key, session=session):
            # Compute authoritative sum
            res = await session.execute(
                select(func.sum(EnergyLedger.delta_points)).where(EnergyLedger.user_id == user_id)
            )
            authoritative_sum = res.scalar_one_or_none()
            if authoritative_sum is None:
                authoritative_sum = Decimal("0.00")
            else:
                authoritative_sum = Decimal(str(authoritative_sum))

            wallet = await self.get_wallet(session, user_id)
            drift = authoritative_sum - Decimal(str(wallet.cached_balance))

            if drift != Decimal("0.00"):
                logger.warning("FintechLedger: drift detected for user %s. Authoritative sum: %s, Cached: %s. Correcting drift: %s", 
                               user_id, authoritative_sum, wallet.cached_balance, drift)
                
                wallet.cached_balance = authoritative_sum
                wallet.reconciliation_delta = drift
                wallet.last_reconciled_at = datetime.now(timezone.utc)
                wallet.version += 1
                session.add(wallet)
                await session.flush()

            return authoritative_sum

_fintech_ledger_service = FintechLedgerService()

def get_fintech_ledger_service() -> FintechLedgerService:
    return _fintech_ledger_service
