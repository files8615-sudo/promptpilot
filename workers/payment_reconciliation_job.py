"""
Payment Reconciliation Background Job
Runs daily to reconcile payment records between database and gateway APIs.
Detects missing payments, mismatched amounts, and stuck webhooks.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import List, Dict, Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import (
    AsyncSessionLocal, FinancialLedger, ProcessedWebhook, Subscription
)
from services.payments.razorpay.razorpay_service import RazorpayGateway
from services.payments.stripe.stripe_service import StripeGateway

logger = logging.getLogger(__name__)


class ReconciliationReport:
    def __init__(self):
        self.total_checked = 0
        self.match_count = 0
        self.mismatch_count = 0
        self.missing_in_db: List[str] = []
        self.missing_in_gw: List[str] = []
        self.discrepancy_amount = Decimal("0.00")
        self.errors: List[str] = []
        self.mismatches: List[Dict[str, Any]] = []


async def reconcile_razorpay_payments(
    db: AsyncSession,
    since_days: int = 7
) -> ReconciliationReport:
    """
    Reconcile Razorpay payments from last N days.
    Fetches payments from Razorpay API and compares with database.
    """
    report = ReconciliationReport()
    razorpay_gw = RazorpayGateway()
    
    since_ts = int((datetime.now(timezone.utc) - timedelta(days=since_days)).timestamp())
    
    try:
        razorpay_payments = await razorpay_gw.client.payment.all({
            "count": 100,
            "from": since_ts
        })
    except Exception as exc:
        report.errors.append(f"Razorpay API error: {exc}")
        return report
    
    for payment in razorpay_payments.get("items", []):
        report.total_checked += 1
        payment_id = payment["id"]
        
        result = await db.execute(
            select(FinancialLedger).where(
                FinancialLedger.provider_payment_id == payment_id
            )
        )
        ledger_entry = result.scalar_one_or_none()
        
        if not ledger_entry:
            report.missing_in_db.append(payment_id)
            continue
        
        gateway_amount = Decimal(payment["amount"]) / 100
        db_amount = ledger_entry.gross_amount
        
        if abs(gateway_amount - db_amount) > Decimal("0.01"):
            report.mismatch_count += 1
            report.discrepancy_amount += abs(gateway_amount - db_amount)
            report.mismatches.append({
                "payment_id": payment_id,
                "gateway_amount": float(gateway_amount),
                "db_amount": float(db_amount),
                "diff": float(abs(gateway_amount - db_amount))
            })
        else:
            report.match_count += 1
    
    db_only = await db.execute(
        select(FinancialLedger).where(
            FinancialLedger.provider == "razorpay",
            FinancialLedger.created_at >= datetime.now(timezone.utc) - timedelta(days=since_days)
        )
    )
    
    gateway_payment_ids = {p["id"] for p in razorpay_payments.get("items", [])}
    for entry in db_only.scalars():
        if entry.provider_payment_id not in gateway_payment_ids:
            report.missing_in_gw.append(entry.provider_payment_id)
    
    return report


async def reconcile_stripe_payments(
    db: AsyncSession,
    since_days: int = 7
) -> ReconciliationReport:
    """
    Reconcile Stripe payments from last N days.
    Fetches payments from Stripe API and compares with database.
    """
    report = ReconciliationReport()
    stripe_gw = StripeGateway()
    
    since_ts = int((datetime.now(timezone.utc) - timedelta(days=since_days)).timestamp())
    
    try:
        stripe_payments = stripe_gw.client.PaymentIntent.list(
            limit=100,
            created={"gte": since_ts}
        )
    except Exception as exc:
        report.errors.append(f"Stripe API error: {exc}")
        return report
    
    for payment in stripe_payments.auto_paging_iter():
        report.total_checked += 1
        payment_id = payment.id
        
        result = await db.execute(
            select(FinancialLedger).where(
                FinancialLedger.provider_payment_id == payment_id
            )
        )
        ledger_entry = result.scalar_one_or_none()
        
        if not ledger_entry:
            report.missing_in_db.append(payment_id)
            continue
        
        gateway_amount = Decimal(payment.amount) / 100
        db_amount = ledger_entry.gross_amount
        
        if abs(gateway_amount - db_amount) > Decimal("0.01"):
            report.mismatch_count += 1
            report.discrepancy_amount += abs(gateway_amount - db_amount)
            report.mismatches.append({
                "payment_id": payment_id,
                "gateway_amount": float(gateway_amount),
                "db_amount": float(db_amount),
                "diff": float(abs(gateway_amount - db_amount))
            })
        else:
            report.match_count += 1
    
    return report


async def check_stuck_webhooks(db: AsyncSession) -> List[Dict[str, Any]]:
    """
    Find webhooks stuck in 'pending' status for more than 10 minutes.
    These indicate processing failures that need manual intervention.
    """
    threshold = datetime.now(timezone.utc) - timedelta(minutes=10)
    
    result = await db.execute(
        select(ProcessedWebhook).where(
            ProcessedWebhook.status == "pending",
            ProcessedWebhook.created_at < threshold
        ).limit(50)
    )
    
    stuck = []
    for webhook in result.scalars():
        stuck.append({
            "event_id": webhook.event_id,
            "provider": webhook.provider,
            "age_minutes": int((datetime.now(timezone.utc) - webhook.created_at).total_seconds() / 60)
        })
    
    return stuck


async def run_daily_reconciliation():
    """
    Main reconciliation job - runs daily at 2 AM UTC.
    Combines Razorpay + Stripe reconciliation and stuck webhook checks.
    """
    logger.info("Starting daily payment reconciliation")
    
    async with AsyncSessionLocal() as db:
        razorpay_report = await reconcile_razorpay_payments(db, since_days=7)
        stripe_report = await reconcile_stripe_payments(db, since_days=7)
        stuck_webhooks = await check_stuck_webhooks(db)
        
        combined_report = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "razorpay": {
                "total_checked": razorpay_report.total_checked,
                "matches": razorpay_report.match_count,
                "mismatches": razorpay_report.mismatch_count,
                "missing_in_db": len(razorpay_report.missing_in_db),
                "missing_in_gateway": len(razorpay_report.missing_in_gw),
                "discrepancy_amount": float(razorpay_report.discrepancy_amount),
                "errors": razorpay_report.errors
            },
            "stripe": {
                "total_checked": stripe_report.total_checked,
                "matches": stripe_report.match_count,
                "mismatches": stripe_report.mismatch_count,
                "missing_in_db": len(stripe_report.missing_in_db),
                "missing_in_gateway": len(stripe_report.missing_in_gw),
                "discrepancy_amount": float(stripe_report.discrepancy_amount),
                "errors": stripe_report.errors
            },
            "stuck_webhooks": stuck_webhooks
        }
        
        if razorpay_report.mismatch_count > 0 or stripe_report.mismatch_count > 0:
            logger.error(
                "Payment reconciliation found discrepancies",
                extra=combined_report
            )
        else:
            logger.info(
                "Payment reconciliation complete - all payments reconciled",
                extra=combined_report
            )
        
        if len(stuck_webhooks) > 0:
            logger.error(
                f"Found {len(stuck_webhooks)} stuck webhooks requiring attention",
                extra={"stuck_webhooks": stuck_webhooks}
            )
        
        return combined_report


if __name__ == "__main__":
    asyncio.run(run_daily_reconciliation())
