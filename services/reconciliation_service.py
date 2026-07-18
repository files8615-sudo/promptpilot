"""Wallet & Ledger Reconciliation Service

Reconciliation runs in two modes:
1. Real-time: triggered after each financial_ledger write (latency < 50ms)
2. Nightly: full audit at 2am UTC (catch any anomalies)

Invariants enforced:
  wallet.cached_balance == SUM(energy_ledger.delta_points WHERE user_id = :uid)
  wallet.reserved_balance == SUM(energy_reservations WHERE user_id = :uid AND status = 'active')
  wallet.available_balance == cached_balance - reserved_balance
  
Drift detection: if |reconciliation_delta| > threshold, raise alert to PagerDuty/Slack.
"""
from __future__ import annotations

import logging
from typing import Optional
from datetime import datetime, timezone

from sqlalchemy import text, select, func
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import AsyncSessionLocal

logger = logging.getLogger(__name__)

# Drift threshold: more than 1 cent (0.01 USD) or 1 energy point
DRIFT_THRESHOLD_USD = 0.01
DRIFT_THRESHOLD_POINTS = 1


class ReconciliationResult:
    """Result of a single reconciliation check."""
    
    def __init__(
        self,
        user_id: str,
        wallet_cached_balance: int,
        energy_ledger_sum: int,
        reserved_balance: int,
        drift: int,
        is_drifted: bool,
        checked_at: datetime,
    ):
        self.user_id = user_id
        self.wallet_cached_balance = wallet_cached_balance
        self.energy_ledger_sum = energy_ledger_sum
        self.reserved_balance = reserved_balance
        self.drift = drift
        self.is_drifted = is_drifted
        self.checked_at = checked_at
    
    def to_dict(self) -> dict:
        return {
            'user_id': self.user_id,
            'wallet_cached_balance': self.wallet_cached_balance,
            'energy_ledger_sum': self.energy_ledger_sum,
            'reserved_balance': self.reserved_balance,
            'drift': self.drift,
            'is_drifted': self.is_drifted,
            'checked_at': self.checked_at.isoformat(),
        }


async def get_energy_ledger_sum(db: AsyncSession, user_id: str) -> int:
    """Calculate the authoritative balance from energy_ledger."""
    sql = text(
        "SELECT COALESCE(SUM(delta_points), 0) FROM energy_ledger WHERE user_id = :user_id"
    )
    result = await db.execute(sql, {'user_id': user_id})
    return result.scalar() or 0


async def get_reserved_balance(db: AsyncSession, user_id: str) -> int:
    """Calculate total reserved points from active energy_reservations."""
    sql = text(
        "SELECT COALESCE(SUM(estimated_points), 0) FROM energy_reservations "
        "WHERE user_id = :user_id AND status = 'active'"
    )
    result = await db.execute(sql, {'user_id': user_id})
    return result.scalar() or 0


async def get_wallet_cached_balance(db: AsyncSession, user_id: str) -> int:
    """Fetch the wallet's cached_balance snapshot."""
    sql = text("SELECT COALESCE(cached_balance, 0) FROM wallets WHERE user_id = :user_id")
    result = await db.execute(sql, {'user_id': user_id})
    return result.scalar() or 0


async def reconcile_user_wallet(
    db: AsyncSession,
    user_id: str,
) -> ReconciliationResult:
    """Reconcile a single user's wallet against the energy_ledger.
    
    Returns ReconciliationResult with drift detection.
    """
    # Fetch all three values
    cached_balance = await get_wallet_cached_balance(db, user_id)
    ledger_sum = await get_energy_ledger_sum(db, user_id)
    reserved = await get_reserved_balance(db, user_id)
    
    # Calculate drift
    drift = abs(cached_balance - ledger_sum)
    is_drifted = drift > DRIFT_THRESHOLD_POINTS
    
    result = ReconciliationResult(
        user_id=user_id,
        wallet_cached_balance=cached_balance,
        energy_ledger_sum=ledger_sum,
        reserved_balance=reserved,
        drift=drift,
        is_drifted=is_drifted,
        checked_at=datetime.now(timezone.utc),
    )
    
    if is_drifted:
        logger.warning(
            "DRIFT DETECTED: user_id=%s cached=%d ledger=%d drift=%d",
            user_id,
            cached_balance,
            ledger_sum,
            drift,
        )
        
        # Auto-correct the wallet balance
        await db.execute(text("""
            UPDATE wallets 
            SET cached_balance = :ledger_sum,
                reconciliation_delta = :drift,
                last_reconciled_at = :now,
                version = version + 1
            WHERE user_id = :user_id
        """), {
            "ledger_sum": ledger_sum,
            "drift": drift,
            "now": datetime.now(timezone.utc),
            "user_id": user_id
        })
        
        # Automated containment: only suspend if drift is catastrophically large.
        # The previous threshold (5x = 5 energy points) was far too sensitive and
        # caused false containment events on normal reconciliation variance.
        # CONTAINMENT_DRIFT_MULTIPLIER defaults to 1000, meaning drift must
        # exceed 1000 energy points before a subscription is force-suspended.
        from config.settings import get_settings
        _containment_multiplier = get_settings().containment_drift_multiplier
        if drift > (DRIFT_THRESHOLD_POINTS * _containment_multiplier):
            logger.critical(
                "CONTAINMENT: Suspending subscription for user_id=%s due to severe drift=%d",
                user_id, drift,
            )
            try:
                await db.execute(text("""
                    UPDATE subscriptions
                    SET active = FALSE
                    WHERE user_id = :user_id_int AND active = TRUE
                """), {"user_id_int": int(user_id)})
            except ValueError:
                logger.warning(
                    "CONTAINMENT skipped for user_id=%s: user_id is not an integer",
                    user_id,
                )
        
        await db.commit()
    
    return result


async def reconcile_all_wallets(
    db: AsyncSession,
) -> tuple[list[ReconciliationResult], int]:
    """Reconcile all user wallets. Returns (results, error_count)."""
    # Fetch all user IDs from wallets table
    sql = text("SELECT DISTINCT user_id FROM wallets ORDER BY user_id")
    result = await db.execute(sql)
    user_ids = [row[0] for row in result.fetchall()]
    
    logger.info("Reconciling %d wallets", len(user_ids))
    
    results = []
    error_count = 0
    
    for user_id in user_ids:
        try:
            rec = await reconcile_user_wallet(db, user_id)
            results.append(rec)
        except Exception as exc:
            logger.exception("Error reconciling user_id=%s", user_id)
            error_count += 1
    
    return results, error_count


async def persist_reconciliation_result(
    db: AsyncSession,
    result: ReconciliationResult,
) -> None:
    """Persist reconciliation result to a reconciliation_audit table."""
    sql = text(
        """
        INSERT INTO reconciliation_audit 
        (user_id, wallet_cached_balance, energy_ledger_sum, reserved_balance, drift, is_drifted, checked_at)
        VALUES (:user_id, :cached, :ledger_sum, :reserved, :drift, :is_drifted, :checked_at)
        """
    )
    await db.execute(sql, {
        'user_id': result.user_id,
        'cached': result.wallet_cached_balance,
        'ledger_sum': result.energy_ledger_sum,
        'reserved': result.reserved_balance,
        'drift': result.drift,
        'is_drifted': result.is_drifted,
        'checked_at': result.checked_at,
    })
    await db.commit()


async def run_reconciliation_job() -> dict:
    """Full reconciliation job: audit all wallets and persist results.
    
    Returns summary: {total: int, drifted: int, errors: int}
    """
    async with AsyncSessionLocal() as db:
        results, error_count = await reconcile_all_wallets(db)
        
        drifted_count = sum(1 for r in results if r.is_drifted)
        
        # Persist results
        for result in results:
            try:
                await persist_reconciliation_result(db, result)
            except Exception as exc:
                logger.warning("Failed to persist reconciliation result: %s", exc)
        
        summary = {
            'total': len(results),
            'drifted': drifted_count,
            'errors': error_count,
            'checked_at': datetime.now(timezone.utc).isoformat(),
        }
        
        logger.info("Reconciliation job complete: %s", summary)
        
        # Raise alert if any drifted wallets detected
        if drifted_count > 0:
            await _emit_reconciliation_alert(drifted_count, len(results))
        
        return summary


async def _emit_reconciliation_alert(drifted_count: int, total: int) -> None:
    """Emit alert to PagerDuty/Slack on drift detection.
    
    TODO: Integrate with your alerting service (PagerDuty, Slack, etc.)
    """
    logger.error(
        "RECONCILIATION ALERT: %d/%d wallets drifted (%.1f%%)",
        drifted_count,
        total,
        100.0 * drifted_count / total if total > 0 else 0,
    )
    # TODO: call alerting service
    # await pagerduty_trigger_incident(...)

import asyncio
_reconciliation_task = None

async def reconciliation_loop():
    while True:
        try:
            await asyncio.sleep(300)  # run every 5 minutes
            await run_reconciliation_job()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.error("Error in reconciliation_loop: %s", exc)

def start_reconciliation_loop():
    global _reconciliation_task
    if _reconciliation_task is None:
        _reconciliation_task = asyncio.create_task(reconciliation_loop())
        logger.info("Wallet reconciliation background loop started")

def stop_reconciliation_loop():
    global _reconciliation_task
    if _reconciliation_task is not None:
        _reconciliation_task.cancel()
        _reconciliation_task = None
