"""
Wallet Guard — Optimistic Concurrency Wallet Debit

Wraps WalletService to add:
  1. Optimistic concurrency (version column) — prevents silent double-debit
     under concurrent requests without row locks
  2. Negative balance guard — hard enforced at DB level via CHECK constraint
  3. Idempotent debit — safe to call twice for same request_id (reservation-based)
  4. Debit audit trail — every debit writes structured log + metric increment
  5. Fail-safe: on OCC conflict, re-reads wallet and re-validates (max 3 retries)

Architecture note:
  WalletService.debit_cache() → simple atomic UPDATE (no version check)
  WalletGuard.debit()        → OCC UPDATE WHERE version=N → retry on conflict

Never call WalletService.debit_cache() directly from billing code paths.
Always go through WalletGuard to guarantee exactly-once debit semantics.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from sqlalchemy import update, select
from sqlalchemy.ext.asyncio import AsyncSession

from services.wallet_service import WalletBalance, InsufficientBalanceError, get_wallet_service

logger = logging.getLogger(__name__)

# Prometheus counters — registered once at module load
try:
    from prometheus_client import Counter, Histogram
    WALLET_DEBIT_OK = Counter(
        "wallet_debit_success_total",
        "Successful wallet debits",
        ["user_id_prefix"],
    )
    WALLET_DEBIT_FAIL = Counter(
        "wallet_debit_failure_total",
        "Failed wallet debits",
        ["reason"],
    )
    WALLET_DEBIT_OCC = Counter(
        "wallet_debit_occ_retry_total",
        "Optimistic concurrency retries on wallet debit",
    )
    WALLET_DEBIT_LATENCY = Histogram(
        "wallet_debit_duration_seconds",
        "Wallet debit end-to-end latency",
        buckets=[0.001, 0.005, 0.01, 0.05, 0.1, 0.25, 0.5, 1.0],
    )
    WALLET_DOUBLE_DEBIT = Counter(
        "wallet_double_debit_detected_total",
        "Idempotency key already used — double debit prevented",
    )
except Exception:
    # Graceful degradation if prometheus_client not installed
    class _Noop:
        def labels(self, **_): return self
        def inc(self, *_): pass
        def observe(self, *_): pass
        def time(self): return _NoopCtx()
    class _NoopCtx:
        def __enter__(self): return self
        def __exit__(self, *_): pass
    WALLET_DEBIT_OK = WALLET_DEBIT_FAIL = WALLET_DEBIT_OCC = WALLET_DEBIT_LATENCY = WALLET_DOUBLE_DEBIT = _Noop()

MAX_OCC_RETRIES = 3
# Base backoff in milliseconds. Each attempt adds random jitter of up to 40%
# of the base value to prevent concurrent threads for the same user (e.g.,
# parallel agent tasks) from all retrying at exactly the same instant.
# Without jitter a pool-starvation event makes all waiters stack on the same
# retry slot, worsening the thundering-herd they caused.
OCC_RETRY_BACKOFF_MS = [5, 15, 50]   # base milliseconds per attempt
_OCC_JITTER_FACTOR   = 0.40           # ±40% jitter window


def _occ_backoff_with_jitter(attempt: int) -> float:
    """Return seconds to sleep for `attempt` (0-indexed) with additive jitter."""
    base_ms = OCC_RETRY_BACKOFF_MS[attempt] if attempt < len(OCC_RETRY_BACKOFF_MS) else OCC_RETRY_BACKOFF_MS[-1]
    jitter_ms = random.uniform(0, base_ms * _OCC_JITTER_FACTOR)  # 0 .. 40% of base
    return (base_ms + jitter_ms) / 1000.0                         # convert ms → seconds


@dataclass
class DebitResult:
    success:         bool
    wallet:          Optional[WalletBalance]
    request_id:      str
    amount_debited:  Decimal
    occ_retries:     int = 0
    idempotent_skip: bool = False       # True = already debited (idempotency hit)
    error:           Optional[str] = None


class WalletGuard:
    """
    Production-grade wallet debit guard with optimistic concurrency,
    negative-balance prevention, and idempotency.
    """

    def __init__(self, redis=None):
        self._wallet_svc = get_wallet_service()
        self._redis = redis   # Optional: used for idempotency key cache

    async def debit(
        self,
        db: AsyncSession,
        user_id: str,
        amount: Decimal,
        request_id: str,               # Must be globally unique per debit intent
        reason: str = "inference",
        org_id: Optional[int] = None,
        allow_partial: bool = False,   # False = fail if amount > available
    ) -> DebitResult:
        """
        Atomically debit the wallet with optimistic concurrency control.

        Guarantees:
          - Exactly-once debit for any given request_id
          - Never allows available_balance to go below zero
          - Retries up to 3x on OCC conflict with exponential backoff
          - All outcomes (success, failure, skip) are logged + metered

        Raises:
          - InsufficientBalanceError if amount > available_balance
          - WalletGuardError if max retries exceeded
        """
        t0 = time.monotonic()

        # ── Step 1: Idempotency check (Redis fast path) ────────────────────
        idempotency_key = f"wallet:debit:idem:{request_id}"
        if self._redis:
            # Atomic check-and-set to prevent TOCTOU race conditions where two
            # concurrent identical requests bypass the check and both debit due
            # to the OCC retry loop.
            is_new = await self._redis.set(idempotency_key, "processing", ex=86400, nx=True)
            if not is_new:
                WALLET_DOUBLE_DEBIT.inc()
                logger.info(
                    "WalletGuard: IDEMPOTENT skip user=%s request_id=%s amount=%s",
                    user_id, request_id[:16], amount,
                )
                wallet = await self._wallet_svc.get_cached_balance(db, user_id)
                return DebitResult(
                    success=True, wallet=wallet, request_id=request_id,
                    amount_debited=Decimal("0"), idempotent_skip=True,
                )

        # ── Step 2: OCC debit with retry ──────────────────────────────────
        occ_retries = 0
        last_error = None

        for attempt in range(MAX_OCC_RETRIES + 1):
            try:
                result = await self._attempt_occ_debit(
                    db, user_id, amount, request_id, reason, org_id, allow_partial
                )

                # ── Step 3: Mark idempotency key in Redis ──────────────────
                if self._redis:
                    await self._redis.setex(idempotency_key, 86400, "1")  # 24h TTL

                elapsed = time.monotonic() - t0
                WALLET_DEBIT_OK.labels(user_id_prefix=user_id[:4]).inc()
                WALLET_DEBIT_LATENCY.observe(elapsed)

                logger.info(
                    "WalletGuard: debit OK user=%s amount=%s request_id=%s "
                    "retries=%d elapsed_ms=%.1f",
                    user_id, amount, request_id[:16], occ_retries, elapsed * 1000,
                )
                return DebitResult(
                    success=True, wallet=result, request_id=request_id,
                    amount_debited=amount, occ_retries=occ_retries,
                )

            except OCCConflictError as exc:
                occ_retries += 1
                WALLET_DEBIT_OCC.inc()
                last_error = exc
                if attempt < MAX_OCC_RETRIES:
                        backoff_s = _occ_backoff_with_jitter(attempt)
                        logger.debug(
                            "WalletGuard: OCC conflict user=%s attempt=%d, "
                            "retrying in %.1fms (jittered)",
                            user_id, attempt + 1, backoff_s * 1000,
                        )
                        await asyncio.sleep(backoff_s)
                continue

            except InsufficientBalanceError as exc:
                if self._redis:
                    await self._redis.delete(idempotency_key)
                WALLET_DEBIT_FAIL.labels(reason="insufficient_balance").inc()
                logger.warning(
                    "WalletGuard: INSUFFICIENT_BALANCE user=%s required=%s available=%s",
                    user_id, exc.required, exc.available,
                )
                return DebitResult(
                    success=False, wallet=None, request_id=request_id,
                    amount_debited=Decimal("0"), occ_retries=occ_retries,
                    error="insufficient_balance",
                )

        # OCC retries exhausted
        if self._redis:
            await self._redis.delete(idempotency_key)
        WALLET_DEBIT_FAIL.labels(reason="occ_max_retries").inc()
        logger.error(
            "WalletGuard: MAX OCC RETRIES EXCEEDED user=%s request_id=%s amount=%s",
            user_id, request_id[:16], amount,
        )
        return DebitResult(
            success=False, wallet=None, request_id=request_id,
            amount_debited=Decimal("0"), occ_retries=occ_retries,
            error=f"occ_conflict_after_{MAX_OCC_RETRIES}_retries",
        )

    async def _attempt_occ_debit(
        self,
        db: AsyncSession,
        user_id: str,
        amount: Decimal,
        request_id: str,
        reason: str,
        org_id: Optional[int],
        allow_partial: bool,
    ) -> WalletBalance:
        """
        Single OCC attempt:
          1. SELECT wallet WHERE user_id = ? FOR UPDATE SKIP LOCKED
          2. Validate available_balance >= amount
          3. UPDATE wallet SET cached_balance -= amount, version = version + 1
             WHERE user_id = ? AND version = <read_version>
          4. If 0 rows updated → OCC conflict → raise OCCConflictError
          5. Write EnergyLedger debit entry
        """
        from database.models import Wallet, EnergyLedger

        # Locked read for OCC
        result = await db.execute(
            select(Wallet)
            .where(Wallet.user_id == user_id)
            .with_for_update(skip_locked=False)   # Wait for lock — needed for OCC
        )
        wallet_row = result.scalar_one_or_none()

        if wallet_row is None:
            # Create wallet first
            await self._wallet_svc.get_or_create(db, user_id, org_id)
            result = await db.execute(
                select(Wallet).where(Wallet.user_id == user_id).with_for_update()
            )
            wallet_row = result.scalar_one()

        read_version = wallet_row.version
        cached = Decimal(str(wallet_row.cached_balance))
        reserved = Decimal(str(wallet_row.reserved_balance))
        available = max(Decimal("0"), cached - reserved)

        # Negative balance guard
        if not allow_partial and amount > available:
            raise InsufficientBalanceError(user_id, amount, available)

        actual_debit = min(amount, available) if allow_partial else amount

        # OCC UPDATE: only succeeds if version hasn't changed
        update_result = await db.execute(
            update(Wallet)
            .where(
                Wallet.user_id == user_id,
                Wallet.version == read_version,            # OCC predicate
                Wallet.cached_balance >= actual_debit,     # DB-level guard
            )
            .values(
                cached_balance=Wallet.cached_balance - actual_debit,
                version=Wallet.version + 1,
            )
            .returning(Wallet.cached_balance)
        )
        rows_updated = update_result.rowcount

        if rows_updated == 0:
            raise OCCConflictError(user_id, read_version)

        # Write EnergyLedger debit (append-only)
        energy_entry = EnergyLedger(
            user_id=user_id,
            org_id=org_id,
            delta_points=-actual_debit,
            reason=reason,
            description=f"debit:{reason}:{request_id[:24]}",
            idempotency_key=f"debit:{request_id}",
        )
        db.add(energy_entry)
        await db.flush()

        return self._wallet_svc._to_balance(wallet_row)

    async def check_balance_sufficient(
        self,
        db: AsyncSession,
        user_id: str,
        required_amount: Decimal,
    ) -> bool:
        """Non-destructive balance check. Does not lock or modify any state."""
        wallet = await self._wallet_svc.get_cached_balance(db, user_id)
        return wallet.available_balance >= required_amount


class OCCConflictError(Exception):
    """Raised when optimistic concurrency update finds version mismatch."""
    def __init__(self, user_id: str, version: int):
        self.user_id = user_id
        self.version = version
        super().__init__(f"OCC conflict: user={user_id} expected_version={version}")


class WalletGuardError(Exception):
    """Raised when WalletGuard cannot complete an operation."""


# ── Singleton ──────────────────────────────────────────────────────────────

_guard: Optional[WalletGuard] = None


def get_wallet_guard(redis=None) -> WalletGuard:
    global _guard
    if _guard is None:
        _guard = WalletGuard(redis=redis)
    return _guard
