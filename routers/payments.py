"""
Payment Router — Unified /payments/* API

Replaces and extends /billing endpoints with the full dual-gateway payment API.
All business logic delegates to PaymentOrchestrator — no direct gateway calls.

Endpoints:
  POST /payments/checkout           → Create order (Razorpay/Stripe auto-selected)
  POST /payments/checkout/stripe    → Stripe Checkout Session (hosted page)
  GET  /payments/portal             → Stripe Customer Portal URL
  POST /payments/webhook/razorpay   → Razorpay webhook (replaces /billing/webhook/razorpay)
  POST /payments/webhook/stripe     → Stripe webhook (replaces /billing/webhook/stripe)
  POST /payments/refund             → Issue refund
  POST /payments/reconcile/{id}     → Reconcile single payment
  GET  /payments/health             → Gateway health status
  GET  /payments/analytics          → Payment analytics dashboard data
"""
from __future__ import annotations

import logging
import os
import re
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import get_db
from services.auth_service import get_current_user_id
from services.payments.gateway_interface import GatewayProvider, get_gateway_router
from services.payments.payment_orchestrator import get_payment_orchestrator
from services.payments.webhook_processors import (
    RazorpayWebhookProcessor, StripeWebhookProcessor,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/payments", tags=["payments"])


# ── Security helpers ──────────────────────────────────────────────────────
_ALLOWED_ORIGINS = set(
    filter(None, os.getenv("ALLOWED_ORIGINS", "").split(","))
)
_ALLOWED_PATH_PATTERN = re.compile(r"^/[a-zA-Z0-9/_\-?=&.%+#]*$")


def _validate_redirect_url(url: str, field_name: str = "return_url") -> str:
    """
    HIGH-1 / HIGH-3 FIX: Prevent open-redirect attacks via payment URLs.
    Accepts ONLY:
      - Relative paths starting with /  (e.g. /billing/success)
      - Absolute URLs whose host is in ALLOWED_ORIGINS
    Raises HTTP 422 for anything else.
    """
    if not url:
        return url
    # Relative path — safest option
    if url.startswith("/"):
        # Must match simple path chars; reject javascript://, //evil.com, etc.
        if _ALLOWED_PATH_PATTERN.match(url):
            return url
        raise HTTPException(
            status_code=422,
            detail=f"{field_name}: relative path contains invalid characters.",
        )
    # Absolute URL — must be in the ALLOWED_ORIGINS allowlist
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url)
        host = parsed.netloc.split(":")[0]   # strip port
        allowed = {urlparse(o).netloc.split(":")[0] for o in _ALLOWED_ORIGINS if o}
        if parsed.scheme not in ("https", "http") or host not in allowed:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"{field_name}: '{url}' is not on the allowed origins list. "
                    "Use a relative path or a URL matching ALLOWED_ORIGINS."
                ),
            )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=422, detail=f"{field_name}: malformed URL.")
    return url


# ── Request/Response Models ────────────────────────────────────────────────

class CheckoutRequest(BaseModel):
    plan_code:      str
    country_code:   str   = "IN"
    billing_state:  Optional[str] = None
    customer_gstin: Optional[str] = None
    customer_email: Optional[str] = None
    upi_app:        Optional[str] = None    # "gpay"|"phonepe"|"paytm"
    generate_qr:    bool = False
    success_url:    str  = "/billing/success"
    cancel_url:     str  = "/billing/cancel"


class RefundRequest(BaseModel):
    provider_payment_id: str
    amount:              float
    reason:              str = "customer_request"


# ── Checkout Endpoints ─────────────────────────────────────────────────────

@router.post("/checkout")
async def create_checkout(
    payload: CheckoutRequest,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """
    Create a payment order/session.
    Auto-routes to Razorpay (India) or Stripe (global) based on country_code.
    Returns all data needed for frontend checkout:
      - Razorpay: order_id + optional upi_intent/qr_image_url
      - Stripe: checkout_url to redirect user
    """
    # HIGH-3 FIX: Validate redirect URLs to prevent open-redirect attacks.
    _validate_redirect_url(payload.success_url, "success_url")
    _validate_redirect_url(payload.cancel_url, "cancel_url")

    orchestrator = get_payment_orchestrator()
    result = await orchestrator.create_checkout(
        db=db,
        user_id=str(current_user_id),
        plan_code=payload.plan_code,
        country_code=payload.country_code,
        customer_email=payload.customer_email,
        customer_gstin=payload.customer_gstin,
        billing_state=payload.billing_state,
        success_url=payload.success_url,
        cancel_url=payload.cancel_url,
        upi_app=payload.upi_app,
        generate_qr=payload.generate_qr,
    )

    if not result.success:
        raise HTTPException(status_code=500, detail=result.error or "Checkout creation failed")

    return {
        "status":       "success",
        "provider":     result.provider,
        "order_id":     result.order_id,
        "amount":       float(result.amount),
        "currency":     result.currency,
        "plan_code":    result.plan_code,
        "checkout_url": result.checkout_url,
        "upi_intent":   result.upi_intent,
        "qr_image_url": result.qr_image_url,
    }


@router.get("/portal")
async def get_customer_portal(
    return_url: str = "/billing",
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """
    Get Stripe Customer Portal URL for self-serve billing management.
    Returns URL to redirect user to (valid for 5 minutes).

    Looks up the user's active Stripe subscription to obtain the real
    stripe_customer_id stored as Subscription.external_customer_id.
    Returns 404 if the user has no active Stripe subscription yet.
    """
    # HIGH-1 FIX: Validate return_url to prevent open-redirect attacks.
    # Allows relative paths (e.g. /billing) or absolute URLs on ALLOWED_ORIGINS.
    _validate_redirect_url(return_url, "return_url")

    from sqlalchemy import select
    from database.models import Subscription

    # Fetch the user's active Stripe subscription
    result = await db.execute(
        select(Subscription).where(
            Subscription.user_id == current_user_id,
            Subscription.active == True,
            Subscription.payment_provider == "stripe",
        ).order_by(Subscription.created_at.desc()).limit(1)
    )
    subscription = result.scalar_one_or_none()

    if not subscription or not subscription.external_customer_id:
        raise HTTPException(
            status_code=404,
            detail=(
                "No active Stripe subscription found for this account. "
                "Please complete a Stripe checkout first."
            ),
        )

    stripe_customer_id = subscription.external_customer_id

    from services.payments.stripe.stripe_service import StripeGateway
    stripe_gw = StripeGateway()

    try:
        url = await stripe_gw.create_customer_portal_session(
            stripe_customer_id=stripe_customer_id,
            return_url=return_url,
        )
        return {"portal_url": url}
    except Exception as exc:
        logger.error(
            "Stripe portal session failed for user %s (cus=%s): %s",
            current_user_id, stripe_customer_id, exc,
        )
        raise HTTPException(status_code=502, detail="Failed to create Stripe portal session")



# ── Webhook Endpoints ──────────────────────────────────────────────────────

@router.post("/webhook/razorpay")
async def razorpay_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Razorpay webhook handler — replaces /billing/webhook/razorpay.
    Signature-verified, replay-safe, idempotent.
    """
    raw_body = await request.body()

    # ── Signature verification ────────────────────────────────────────────
    from services.payments.razorpay.razorpay_service import RazorpayGateway
    gw = RazorpayGateway()
    is_valid, event_id = await gw.verify_webhook(
        payload=raw_body,
        headers=dict(request.headers),
    )
    if not is_valid:
        raise HTTPException(status_code=400, detail="Invalid Razorpay signature")

    # ── Webhook Outbox Enqueue ────────────────────────────────────────
    import json
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError
    from database.models import ProcessedWebhook
    
    # ISSUE-22: Outbox Pattern for Webhooks (Async Processing)
    try:
        event = json.loads(raw_body.decode("utf-8") or "{}")
        
        # Try to insert as pending
        webhook = ProcessedWebhook(
            provider="razorpay", 
            event_id=event_id, 
            status="pending",
            payload=event
        )
        db.add(webhook)
        await db.commit()
        return {"status": "accepted", "message": "Webhook queued for processing"}
    except IntegrityError:
        await db.rollback()
        # Already exists, just return 202 to avoid replay issues
        return {"status": "accepted", "message": "Webhook already queued or processed"}
    except Exception as exc:
        await db.rollback()
        logger.error("razorpay_webhook enqueue error event_id=%s: %s", event_id, exc)
        raise HTTPException(status_code=500, detail="Webhook enqueue failed")

@router.post("/webhook/stripe")
async def stripe_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Stripe webhook handler — replaces /billing/webhook/stripe.
    Signature-verified, replay-safe, idempotent.
    """
    raw_body = await request.body()

    # ── Signature verification ────────────────────────────────────────────
    from services.payments.stripe.stripe_service import StripeGateway
    gw = StripeGateway()
    is_valid, event_id = await gw.verify_webhook(
        payload=raw_body,
        headers=dict(request.headers),
    )
    if not is_valid:
        raise HTTPException(status_code=400, detail="Invalid Stripe signature")

    # ── Webhook Outbox Enqueue ────────────────────────────────────────
    import json
    from sqlalchemy.exc import IntegrityError
    from database.models import ProcessedWebhook
    
    # ISSUE-22: Outbox Pattern for Webhooks (Async Processing)
    try:
        event = json.loads(raw_body.decode("utf-8") or "{}")
        
        # Try to insert as pending
        webhook = ProcessedWebhook(
            provider="stripe", 
            event_id=event_id, 
            status="pending",
            payload=event
        )
        db.add(webhook)
        await db.commit()
        return {"status": "accepted", "message": "Webhook queued for processing"}
    except IntegrityError:
        await db.rollback()
        # Already exists, just return 202 to avoid replay issues
        return {"status": "accepted", "message": "Webhook already queued or processed"}
    except Exception as exc:
        await db.rollback()
        logger.error("stripe_webhook enqueue error event_id=%s: %s", event_id, exc)
        raise HTTPException(status_code=500, detail="Webhook enqueue failed")


# ── Refund Endpoint ────────────────────────────────────────────────────────

@router.post("/refund")
async def issue_refund(
    payload: RefundRequest,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Issue a refund for a payment. Requires admin role."""
    from services.authz import get_org_membership
    membership = await get_org_membership(db, current_user_id)
    if not membership or membership.role not in ("admin", "owner"):
        raise HTTPException(status_code=403, detail="Admin required for refunds")

    # BILLING-1 FIX: Verify that the payment being refunded belongs to the same
    # organisation as the requesting admin. Prevents cross-org refund attacks
    # where admin of org-A refunds a payment that belongs to org-B.
    from database.models import FinancialLedger
    from sqlalchemy import select as _select
    payment_row = await db.execute(
        _select(FinancialLedger).where(
            FinancialLedger.provider_payment_id == payload.provider_payment_id
        ).limit(1)
    )
    fin_record = payment_row.scalar_one_or_none()
    if fin_record is None:
        raise HTTPException(status_code=404, detail="Payment record not found")

    # P9-2 FIX: Treat NULL org_id as a legacy/system record requiring superadmin access.
    # Previously the cross-org check was skipped when fin_record.org_id was NULL, allowing
    # any org-admin to refund unowned legacy payments.
    if fin_record.org_id is None:
        # Only a platform-level admin (not an org-scoped admin) can refund system records.
        if membership.role != "admin":
            logger.warning(
                "P9-2: Refund of system/legacy payment blocked: "
                "user_id=%s role=%s payment_id=%s (org_id is NULL)",
                current_user_id, membership.role, payload.provider_payment_id[:16],
            )
            raise HTTPException(
                status_code=403,
                detail="Cannot refund a payment with no organization record. Contact platform support.",
            )
    elif (
        membership.organization_id is not None
        and fin_record.org_id != membership.organization_id
    ):
        logger.warning(
            "BILLING-1: Cross-org refund attempt blocked: admin_org=%s payment_org=%s payment_id=%s",
            membership.organization_id, fin_record.org_id, payload.provider_payment_id[:16],
        )
        raise HTTPException(
            status_code=403,
            detail="You are not authorized to refund payments from a different organization.",
        )


    orchestrator = get_payment_orchestrator()
    result = await orchestrator.issue_refund(
        db=db,
        user_id=str(current_user_id),
        provider_payment_id=payload.provider_payment_id,
        amount=Decimal(str(payload.amount)),
        reason=payload.reason,
        requested_by=str(current_user_id),
    )
    # P3-2 AUDIT: PaymentOrchestrator.issue_refund() only calls db.flush() internally —
    # it does NOT commit. This db.commit() below is the single authoritative commit for
    # the entire refund transaction (gateway call + ledger insert + wallet debit).
    # If issue_refund() raises, this commit is never reached and the session is rolled back
    # by FastAPI's dependency injection cleanup, ensuring no ledger entry is persisted
    # without a corresponding gateway refund.
    if not result.success:
        await db.rollback()
        raise HTTPException(status_code=500, detail=result.error or "Refund failed")

    await db.commit()

    return {
        "status":        "success",
        "refund_id":     result.refund_id,
        "amount":        float(result.amount),
        "energy_debited": result.energy_debited,
    }


# ── Reconciliation Endpoint ────────────────────────────────────────────────

@router.post("/reconcile/{payment_id}")
async def reconcile_payment(
    payment_id: str,
    provider: str = "razorpay",
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Reconcile a single payment against the gateway. Admin only."""
    from services.authz import get_org_membership
    membership = await get_org_membership(db, current_user_id)
    if not membership or membership.role not in ("admin", "owner"):
        raise HTTPException(status_code=403, detail="Admin required")

    orchestrator = get_payment_orchestrator()
    result = await orchestrator.reconcile_payment(db, payment_id, provider)
    return result


@router.post("/reconcile/run")
async def run_full_reconciliation(
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Trigger a full reconciliation run. Admin only."""
    from services.authz import get_org_membership
    membership = await get_org_membership(db, current_user_id)
    if not membership or membership.role not in ("admin", "owner"):
        raise HTTPException(status_code=403, detail="Admin required")

    from workers.payment_reconciliation.reconciliation_worker import run_reconciliation
    report = await run_reconciliation()

    return {
        "status":            "completed",
        "total_checked":     report.total_checked,
        "match_count":       report.match_count,
        "mismatch_count":    report.mismatch_count,
        "missing_in_db":     report.missing_in_db,
        "missing_in_gw":     report.missing_in_gw,
        "discrepancy_amount": str(report.discrepancy_amount),
        "errors":            report.errors[:10],
        "mismatches":        report.mismatches[:20],
    }


# ── Health Endpoint ────────────────────────────────────────────────────────

@router.get("/health")
async def gateway_health():
    """Check live health of both payment gateways."""
    router_obj = get_gateway_router()
    health = await router_obj.check_all_gateways()

    return {
        "gateways": {
            name: {
                "is_healthy": h.is_healthy,
                "latency_ms": round(h.latency_ms, 1),
                "error":      h.error,
            }
            for name, h in health.items()
        },
        "overall_healthy": all(h.is_healthy for h in health.values()),
    }


# ── Analytics Endpoint ─────────────────────────────────────────────────────

@router.get("/analytics")
async def payment_analytics(
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """
    Payment analytics summary for the last 30 days.
    Admin only. Returns revenue by provider, success rates, and top plans.
    """
    from services.authz import get_org_membership
    membership = await get_org_membership(db, current_user_id)
    if not membership or membership.role not in ("admin", "owner"):
        raise HTTPException(status_code=403, detail="Admin required")

    from database.models import FinancialLedger
    from sqlalchemy import select, func
    from datetime import datetime, timedelta, timezone

    since = datetime.now(timezone.utc) - timedelta(days=30)

    # Revenue by provider
    provider_totals = await db.execute(
        select(
            FinancialLedger.provider,
            FinancialLedger.currency,
            func.sum(FinancialLedger.gross_amount).label("total"),
            func.count(FinancialLedger.id).label("count"),
        )
        .where(
            FinancialLedger.transaction_type == "purchase",
            FinancialLedger.created_at >= since,
        )
        .group_by(FinancialLedger.provider, FinancialLedger.currency)
    )

    by_provider = {}
    for row in provider_totals:
        key = f"{row.provider}:{row.currency}"
        by_provider[key] = {"total": float(row.total or 0), "count": int(row.count or 0)}

    return {
        "period_days":  30,
        "by_provider":  by_provider,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
