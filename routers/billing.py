from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Any, Dict
import hashlib
import hmac
import json
import os
import time

from database.models import Plan
from dependencies import get_db, require_mfa
from governance_service import GovernanceService
import shared_state
from services.auth_service import get_current_user_id
from services.authz import get_org_membership
from services.plan_enforcement import invalidate_plan_cache
from services.plan_config import (
    FREE,
    TEAM,
    get_plan_catalog,
    get_plan_limits,
    get_plan_pricing,
    normalize_plan,
    plan_from_db_code,
)
import ipaddress
import traceback

router = APIRouter(prefix="/billing", tags=["billing"])
v1_router = APIRouter(prefix="/v1", tags=["billing"])

_DB_PLAN_CANDIDATES: dict[str, tuple[str, ...]] = {
    FREE: ("free",),
    "starter": ("starter",),
    "pro": ("pro", "professional"),
    TEAM: ("team", "pro_plus", "business", "enterprise", "internal"),
}


def _plans_by_canonical_code(plans: list[Plan]) -> dict[str, Plan]:
    by_code: dict[str, Plan] = {}
    for plan in plans:
        canonical = plan_from_db_code(plan.code)
        # Prefer the new canonical DB row when both old and new codes exist.
        if canonical not in by_code or plan.code == canonical:
            by_code[canonical] = plan
    return by_code


def _billing_plan_catalog_response(plans: list[Plan]) -> dict[str, list[dict[str, Any]]]:
    db_by_code = _plans_by_canonical_code(plans)
    response_plans: list[dict[str, Any]] = []
    for plan_entry in get_plan_catalog(include_free=True):
        db_plan = db_by_code.get(plan_entry["code"])
        response_plans.append(
            {
                **plan_entry,
                # AUTH-C2 SECURITY FIX: Do NOT expose internal DB integer PKs in the
                # unauthenticated plan catalog. Returning raw `id` values leaks DB
                # schema and enables enumeration attacks. The plan `code` field is
                # the stable public identifier for all client-side references.
                # "id" is intentionally omitted here.
                "active": bool(getattr(db_plan, "active", True)),
            }
        )
    return {"plans": response_plans}


async def _list_available_plans_response(db: AsyncSession) -> dict[str, list[dict[str, Any]]]:
    result = await db.execute(select(Plan).filter(Plan.active == True))
    plans = result.scalars().all()
    return _billing_plan_catalog_response(plans)


@router.get("/plans")
async def list_available_plans(db: AsyncSession = Depends(get_db)):
    """Return all active billing plans available for subscription."""
    try:
        return await _list_available_plans_response(db)
    except Exception:
        import logging
        logger = logging.getLogger(__name__)
        logger.exception("Exception in /api/billing/plans:")
        raise



# ── P1-2: Webhook source IP allowlist (defense-in-depth) ──────────────────────
class V1BillingRequest(BaseModel):
    action: str = "list_plans"


@v1_router.get("/billing")
async def get_v1_billing(db: AsyncSession = Depends(get_db)):
    """Return the v1 billing catalog with USD-primary and INR display prices."""
    return await _list_available_plans_response(db)


@v1_router.post("/billing")
async def post_v1_billing(payload: V1BillingRequest, db: AsyncSession = Depends(get_db)):
    """v1 billing entrypoint. The initial action returns the plan catalog."""
    if payload.action not in {"list_plans", "plans"}:
        raise HTTPException(status_code=400, detail="Unsupported billing action")
    return await _list_available_plans_response(db)


# Stripe publishes webhook IPs at https://stripe.com/docs/ips
# Razorpay IPs available on request from their support team
_raw_stripe_ips = os.getenv("STRIPE_WEBHOOK_IP_ALLOWLIST", "")
_raw_razorpay_ips = os.getenv("RAZORPAY_WEBHOOK_IP_ALLOWLIST", "")
_SKIP_IP_CHECK = os.getenv("WEBHOOK_SKIP_IP_CHECK", "false").lower() in ("1", "true", "yes")

def _parse_ip_networks(raw: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    nets = []
    for entry in raw.split(","):
        entry = entry.strip()
        if entry:
            try:
                nets.append(ipaddress.ip_network(entry, strict=False))
            except ValueError:
                pass
    return nets

STRIPE_IP_ALLOWLIST = _parse_ip_networks(_raw_stripe_ips)
RAZORPAY_IP_ALLOWLIST = _parse_ip_networks(_raw_razorpay_ips)


def _verify_webhook_source_ip(request: Request, provider: str) -> None:
    """Reject webhook requests from non-whitelisted IPs (defense-in-depth)."""
    if _SKIP_IP_CHECK:
        return
    allowlist = STRIPE_IP_ALLOWLIST if provider == "stripe" else RAZORPAY_IP_ALLOWLIST
    if not allowlist:
        env = os.getenv("ENVIRONMENT", os.getenv("APP_ENV", "development")).lower()
        if env in ("production", "prod", "staging"):
            raise HTTPException(
                status_code=503,
                detail=f"{provider} webhook IP allowlist is not configured",
            )
        return
    client_ip = request.client.host if request.client else "0.0.0.0"
    try:
        addr = ipaddress.ip_address(client_ip)
        if not any(addr in net for net in allowlist):
            raise HTTPException(
                status_code=403,
                detail=f"Webhook source IP {client_ip} not in {provider} allowlist",
            )
    except ValueError:
        raise HTTPException(status_code=403, detail="Invalid source IP")

from sqlalchemy.exc import IntegrityError
from database.models import Plan, ProcessedWebhook, BillingLedger

_STRIPE_TOLERANCE_SECONDS = int(os.getenv("STRIPE_WEBHOOK_TOLERANCE_SECONDS", "30"))

async def _acquire_webhook_lock(db: AsyncSession, provider: str, event_id: str, retries: int = 3) -> ProcessedWebhook:
    import asyncio
    # Use FOR UPDATE to serialize access to the same webhook event
    try:
        result = await db.execute(
            select(ProcessedWebhook)
            .filter_by(provider=provider, event_id=event_id)
            .with_for_update(nowait=True)
        )
        webhook = result.scalars().first()
    except Exception as exc:
        raise HTTPException(status_code=409, detail="Lock acquisition timeout, event is locked") from exc
    
    if webhook:
        if webhook.status == "completed":
            raise HTTPException(status_code=409, detail="Replay detected")
        if webhook.status == "processing":
            raise HTTPException(status_code=409, detail="Event is already being processed")
        if webhook.status == "rejected":
            raise HTTPException(status_code=409, detail="Event was previously rejected and cannot be retried")
        
        # Reset to processing if it was failed
        webhook.status = "processing"
        await db.commit()
        await db.refresh(webhook)
        return webhook

    # Atomic creation
    webhook = ProcessedWebhook(provider=provider, event_id=event_id, status="processing")
    db.add(webhook)
    try:
        await db.commit()
        await db.refresh(webhook)
    except IntegrityError:
        await db.rollback()
        if retries <= 0:
            raise HTTPException(status_code=409, detail="Lock acquisition failed after retries")
        await asyncio.sleep(0.1)
        # Fallback to locking the existing row created by the competitor
        return await _acquire_webhook_lock(db, provider, event_id, retries - 1)
    return webhook


def _parse_stripe_signature(sig_header: str) -> tuple[str, str]:
    parts = [p.strip() for p in (sig_header or "").split(",") if p.strip()]
    ts = ""
    v1 = ""
    for part in parts:
        if part.startswith("t="):
            ts = part[2:]
        elif part.startswith("v1="):
            v1 = part[3:]
    return ts, v1


def _get_webhook_secrets(provider: str) -> tuple[str, str, int]:
    prefix = provider.upper()
    json_config = os.getenv(f"{prefix}_WEBHOOK_SECRETS_JSON")
    if json_config:
        try:
            import json
            cfg = json.loads(json_config)
            return cfg.get("active_secret", ""), cfg.get("previous_secret", ""), int(cfg.get("rotated_at", 0))
        except Exception:
            pass
    active = os.getenv(f"{prefix}_WEBHOOK_SECRET", "")
    prev = os.getenv(f"{prefix}_WEBHOOK_SECRET_PREV", "")
    rot = int(os.getenv(f"{prefix}_WEBHOOK_SECRET_ROTATED_AT", "0"))
    return active, prev, rot

from prometheus_client import Counter, Histogram
from metrics import _safe_metric

WEBHOOK_VERIFY_ACTIVE = _safe_metric(Counter, "webhook_verify_active_secret_hit", "Active secret hit count", ["provider"])
WEBHOOK_VERIFY_PREVIOUS = _safe_metric(Counter, "webhook_verify_previous_secret_hit", "Previous secret hit count", ["provider"])
WEBHOOK_VERIFY_FAILURE = _safe_metric(Counter, "webhook_verify_failure", "Webhook verification failure count", ["provider"])
WEBHOOK_CLOCK_SKEW = _safe_metric(Histogram, "webhook_clock_skew_seconds", "Webhook clock skew in seconds", ["provider"])

def _verify_stripe_request(request: Request, body: bytes) -> str:
    active_secret, previous_secret, rotated_at = _get_webhook_secrets("stripe")
    if not active_secret:
        raise HTTPException(status_code=500, detail="Stripe webhook secret not configured")

    now = int(time.time())
    if rotated_at > 0 and now - rotated_at > 60 * 86400:
        raise HTTPException(status_code=500, detail="SecurityError: Webhook secret expired")

    sig_header = request.headers.get("Stripe-Signature", "")
    timestamp, sent_signature = _parse_stripe_signature(sig_header)
    if not timestamp or not sent_signature:
        WEBHOOK_VERIFY_FAILURE.labels(provider="stripe").inc()
        raise HTTPException(status_code=400, detail="Invalid Stripe signature header")

    try:
        ts_int = int(timestamp)
    except ValueError as exc:
        WEBHOOK_VERIFY_FAILURE.labels(provider="stripe").inc()
        raise HTTPException(status_code=400, detail="Invalid Stripe signature timestamp") from exc

    WEBHOOK_CLOCK_SKEW.labels(provider="stripe").observe(now - ts_int)

    if abs(now - ts_int) > _STRIPE_TOLERANCE_SECONDS:
        WEBHOOK_VERIFY_FAILURE.labels(provider="stripe").inc()
        raise HTTPException(status_code=400, detail="Stripe signature timestamp outside tolerance")

    signed_payload = f"{timestamp}.{body.decode('utf-8')}".encode("utf-8")
    
    def _check_sig(sec: str) -> bool:
        if not sec: return False
        expected = hmac.new(sec.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, sent_signature)

    if _check_sig(active_secret):
        WEBHOOK_VERIFY_ACTIVE.labels(provider="stripe").inc()
    elif _check_sig(previous_secret):
        WEBHOOK_VERIFY_PREVIOUS.labels(provider="stripe").inc()
    else:
        WEBHOOK_VERIFY_FAILURE.labels(provider="stripe").inc()
        raise HTTPException(status_code=400, detail="Invalid Stripe webhook signature")

    # Use the stripe event ID from the payload as the idempotency key, or fallback to timestamp+signature
    try:
        event = json.loads(body.decode("utf-8") or "{}")
        event_id = event.get("id")
    except:
        event_id = None
    return event_id or f"stripe:{timestamp}:{sent_signature}"


def _verify_razorpay_request(request: Request, body: bytes) -> str:
    active_secret, previous_secret, rotated_at = _get_webhook_secrets("razorpay")
    if not active_secret:
        raise HTTPException(status_code=500, detail="Razorpay webhook secret not configured")

    now = int(time.time())
    if rotated_at > 0 and now - rotated_at > 60 * 86400:
        raise HTTPException(status_code=500, detail="SecurityError: Webhook secret expired")

    sent_signature = request.headers.get("X-Razorpay-Signature", "")
    if not sent_signature:
        WEBHOOK_VERIFY_FAILURE.labels(provider="razorpay").inc()
        raise HTTPException(status_code=400, detail="Missing Razorpay signature header")

    # ISSUE-15: Razorpay sends created_at inside the JSON body, not as a header.
    # We parse the body to find the event's created_at timestamp.
    try:
        event = json.loads(body.decode("utf-8") or "{}")
        event_ts = event.get("created_at")
        if event_ts:
            event_ts = int(event_ts)
            if abs(now - event_ts) > _STRIPE_TOLERANCE_SECONDS:
                WEBHOOK_VERIFY_FAILURE.labels(provider="razorpay").inc()
                raise HTTPException(status_code=400, detail="Razorpay webhook timestamp outside tolerance")
            WEBHOOK_CLOCK_SKEW.labels(provider="razorpay").observe(now - event_ts)
    except ValueError:
        WEBHOOK_VERIFY_FAILURE.labels(provider="razorpay").inc()
        raise HTTPException(status_code=400, detail="Invalid Razorpay timestamp")
    except json.JSONDecodeError:
        pass # If body is not valid JSON, signature check will fail anyway

    def _check_sig(sec: str) -> bool:
        if not sec: return False
        expected = hmac.new(sec.encode("utf-8"), body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, sent_signature)

    if _check_sig(active_secret):
        WEBHOOK_VERIFY_ACTIVE.labels(provider="razorpay").inc()
    elif _check_sig(previous_secret):
        WEBHOOK_VERIFY_PREVIOUS.labels(provider="razorpay").inc()
    else:
        WEBHOOK_VERIFY_FAILURE.labels(provider="razorpay").inc()
        raise HTTPException(status_code=400, detail="Invalid Razorpay webhook signature")

    # SECURITY (BILL-M1): X-Razorpay-Event-Id is required for strong idempotency.
    # However, Razorpay's documentation does not guarantee this header on all
    # webhook versions. We implement a fallback idempotency key derived from
    # stable event fields so we never hard-reject a genuine webhook.
    event_id = request.headers.get("X-Razorpay-Event-Id")
    if not event_id:
        import logging as _log_mod
        _log_mod.getLogger(__name__).warning(
            "razorpay_webhook: missing X-Razorpay-Event-Id header; "
            "using body-derived fallback idempotency key"
        )
        try:
            _fb_event = json.loads(body.decode("utf-8") or "{}")
            _fb_type  = _fb_event.get("event", "unknown")
            _fb_entity = (
                _fb_event.get("payload", {}).get("payment", {}).get("entity", {})
                or _fb_event.get("payload", {}).get("subscription", {}).get("entity", {})
            )
            _fb_id  = _fb_entity.get("id", "")
            _fb_ts  = str(_fb_event.get("created_at", int(time.time())))
            import hashlib as _hashlib
            event_id = "rzp-fallback:" + _hashlib.sha256(
                f"{_fb_type}:{_fb_id}:{_fb_ts}".encode()
            ).hexdigest()[:32]
        except Exception:
            WEBHOOK_VERIFY_FAILURE.labels(provider="razorpay").inc()
            raise HTTPException(status_code=400, detail="Cannot derive idempotency key from Razorpay event")

    return event_id


def _normalize_plan_code(plan_code: str) -> str:
    return normalize_plan(plan_code)


async def _resolve_plan(db: AsyncSession, plan_code: str) -> Plan:
    normalized_plan_code = _normalize_plan_code(plan_code)
    candidates = _DB_PLAN_CANDIDATES.get(normalized_plan_code, (normalized_plan_code,))
    plan_result = await db.execute(select(Plan).filter(Plan.code.in_(candidates)))
    plans = plan_result.scalars().all()
    plan = next((p for code in candidates for p in plans if p.code == code), None)
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found")
    return plan


async def _get_primary_org_id(db: AsyncSession, user_id: int) -> int | None:
    membership = await get_org_membership(db, user_id)
    return membership.organization_id if membership else None


def _resolve_checkout_amount_paise(plan: Plan) -> int:
    pricing = get_plan_pricing(plan_from_db_code(plan.code))
    if pricing.price_inr > 0:
        return int(round(pricing.price_inr * 100))
    return 0


class CheckoutRequest(BaseModel):
    provider: str | None = None
    plan_code: str
    simulate_success: bool = False
    country: str = "IN"
    region: str | None = None
    customer_gstin: str | None = None
    customer_email: str | None = None
    success_url: str | None = None
    cancel_url: str | None = None


@router.post("/checkout-session")
async def create_checkout_session(
    payload: CheckoutRequest,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
    mfa_payload: Dict[str, Any] = Depends(require_mfa),
):
    org_id = await _get_primary_org_id(db, current_user_id)
    await GovernanceService(db).add_audit_log(
        current_user_id,
        "billing_checkout_attempt",
        "subscription",
        metadata={
            "provider": (payload.provider or ("razorpay" if (payload.country or "IN").upper() == "IN" else "stripe")),
            "plan": payload.plan_code,
            "country": payload.country,
            "simulated": payload.simulate_success,
        },
        organization_id=org_id,
    )

    if payload.simulate_success:
        raise HTTPException(status_code=403, detail="Simulated billing upgrades are disabled.")

    country = (payload.country or "IN").upper()
    provider = (payload.provider or ("razorpay" if country == "IN" else "stripe")).lower()
    normalized_plan_code = _normalize_plan_code(payload.plan_code)

    if provider == "stripe" or country != "IN":
        from services.payments.payment_orchestrator import get_payment_orchestrator

        app_base = os.getenv(
            "APP_URL", os.getenv("FRONTEND_URL", "http://localhost:5173")
        ).rstrip("/")
        success_url = payload.success_url or f"{app_base}/billing?stripe_success=1"
        cancel_url = payload.cancel_url or f"{app_base}/billing?stripe_cancel=1"

        result = await get_payment_orchestrator().create_checkout(
            db=db,
            user_id=str(current_user_id),
            plan_code=normalized_plan_code,
            country_code=country,
            customer_email=payload.customer_email,
            customer_gstin=payload.customer_gstin,
            billing_state=payload.region,
            success_url=success_url,
            cancel_url=cancel_url,
        )
        if not result.success:
            raise HTTPException(
                status_code=500,
                detail=result.error or "Stripe checkout creation failed",
            )
        return {
            "status": "success",
            "provider": "stripe",
            "order_id": result.order_id,
            "checkout_url": result.checkout_url,
            "amount": float(result.amount),
            "currency": result.currency,
            "plan_code": result.plan_code,
        }

    if provider != "razorpay":
        raise HTTPException(status_code=400, detail="Unsupported billing provider")

    plan = await _resolve_plan(db, payload.plan_code)
    normalized_plan_code = _normalize_plan_code(payload.plan_code)
    amount_paise = _resolve_checkout_amount_paise(plan)
    if amount_paise <= 0:
        raise HTTPException(status_code=400, detail="Plan is not billable")

    from services.tax_service import get_tax_service
    from decimal import Decimal
    subtotal_inr = Decimal(amount_paise) / Decimal("100")
    tax_breakdown = get_tax_service().calculate(
        subtotal=subtotal_inr,
        country=payload.country,
        region=payload.region,
        customer_gstin=payload.customer_gstin
    )
    final_amount_paise = int(tax_breakdown.total * Decimal("100"))

    from services.billing_service import create_order

    try:
        order = create_order(
            amount=final_amount_paise,
            currency="INR",
            receipt=f"user_{current_user_id}_{normalized_plan_code}",
            notes={
                "user_id": str(current_user_id),
                "plan_code": normalized_plan_code,
                "country": payload.country,
                "region": payload.region or "",
                "gstin": payload.customer_gstin or "",
            },
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "status": "success",
        "provider": "razorpay",
        "order_id": order.get("id"),
        "amount": final_amount_paise,
        "currency": "INR",
        "plan_code": normalized_plan_code,
        "tax_breakdown": {
            "subtotal": float(tax_breakdown.subtotal),
            "tax_amount": float(tax_breakdown.tax_amount),
            "total": float(tax_breakdown.total),
            "tax_type": tax_breakdown.tax_type,
        }
    }


async def _record_subscription_event(
    db: AsyncSession,
    user_id: int,
    org_id: int | None,
    event_type: str,
    from_plan: str | None,
    to_plan: str,
    provider: str,
    provider_event_id: str,
    amount_inr: float,
    subscription_version: int,
) -> None:
    """P2-3: Append-only subscription state log. Never mutated after insert."""
    from database.models import SubscriptionEvent
    from sqlalchemy.exc import IntegrityError
    try:
        ev = SubscriptionEvent(
            user_id=str(user_id),
            org_id=org_id,
            event_type=event_type,
            from_plan=from_plan,
            to_plan=to_plan,
            provider=provider,
            provider_event_id=provider_event_id,
            amount_inr=amount_inr,
            subscription_version=subscription_version,
        )
        db.add(ev)
        await db.flush()
    except IntegrityError:
        # Duplicate provider_event_id — idempotent, skip
        await db.rollback()


async def _atomic_process_webhook_upgrade(db: AsyncSession, gov: GovernanceService, user_id: int, plan_code: str, provider: str, event_id: str, amount_inr: float, tax_breakdown=None):
    from database.models import Subscription, Plan, BillingLedger, FinancialLedger, EnergyLedger
    org_id = await _get_primary_org_id(db, user_id)

    # Ensure subscription exists before locking
    await gov.get_or_create_subscription(user_id)

    # 1. Lock subscription row (FOR UPDATE)
    sub_result = await db.execute(
        select(Subscription)
        .filter(Subscription.user_id == user_id)
        .with_for_update()
    )
    sub = sub_result.scalars().first()
    if not sub:
        return

    normalized_plan_code = _normalize_plan_code(plan_code)
    try:
        plan = await _resolve_plan(db, normalized_plan_code)
    except HTTPException:
        plan = None

    if plan:
        # Record previous plan for audit trail
        from services.plan_config import plan_from_db_code
        prev_plan_code: str | None = None
        if sub.plan_id:
            try:
                prev_plan_result = await db.execute(select(Plan).filter(Plan.id == sub.plan_id))
                prev_plan = prev_plan_result.scalars().first()
                if prev_plan:
                    prev_plan_code = plan_from_db_code(prev_plan.code)
            except Exception:
                pass

        sub.plan_id = plan.id
        sub.quota_used = 0
        sub.active = True
        # P2-2: Increment optimistic-lock version on every state mutation
        sub.subscription_version = (sub.subscription_version or 0) + 1
        new_version = sub.subscription_version

        if org_id:
            ledger_result = await db.execute(
                select(BillingLedger).filter(
                    BillingLedger.organization_id == org_id,
                    BillingLedger.period_start == sub.period_start,
                    BillingLedger.period_end == sub.period_end
                ).with_for_update()
            )
            ledger = ledger_result.scalars().first()
            if ledger:
                ledger.status = "billed"
                ledger.billed_amount_inr = amount_inr

        # 3. Create FinancialLedger entry
        from decimal import Decimal
        net_amount = amount_inr
        tax_amount = 0.0
        tax_type = None
        tax_country = None
        tax_region = None
        if tax_breakdown:
            tax_amount = float(tax_breakdown.tax_amount)
            net_amount = float(tax_breakdown.subtotal)
            tax_type = tax_breakdown.tax_type
            tax_country = tax_breakdown.tax_country
            tax_region = tax_breakdown.tax_region

        fin_entry = FinancialLedger(
            user_id=str(user_id),
            org_id=org_id,
            transaction_type="purchase",
            currency="INR",
            gross_amount=amount_inr,
            net_amount=net_amount,
            tax_rate=float(tax_breakdown.tax_rate) if tax_breakdown else 0.0,
            tax_amount=tax_amount,
            tax_type=tax_type,
            tax_country=tax_country,
            tax_region=tax_region,
            provider=provider,
            provider_payment_id=event_id
        )
        db.add(fin_entry)
        await db.flush()

        # 4. Credit the configured plan credits. Users never see provider prices.
        points_to_credit = Decimal(str(get_plan_limits(normalized_plan_code).monthly_credits))
        energy_entry = EnergyLedger(
            user_id=str(user_id),
            org_id=org_id,
            delta_points=points_to_credit,
            reason="purchase_credit",
            description=f"Subscription upgrade to {plan_code}",
            related_financial_id=fin_entry.id,
            idempotency_key=f"{provider}:{event_id}"
        )
        db.add(energy_entry)
        
        await db.commit()
        await invalidate_plan_cache(str(user_id))

        # P2-3: Write append-only subscription event record
        await _record_subscription_event(
            db=db,
            user_id=user_id,
            org_id=org_id,
            event_type="upgraded",
            from_plan=prev_plan_code,
            to_plan=normalized_plan_code,
            provider=provider,
            provider_event_id=event_id,
            amount_inr=amount_inr,
            subscription_version=new_version,
        )
        # Req 7 (P1) + P2-1 + P2-4: Emit versioned event via Outbox
        await _emit_plan_upgraded_event(db, user_id, normalized_plan_code, new_version)

        await db.commit()

        await gov.add_audit_log(
            user_id,
            f"{provider}_upgrade",
            "subscription",
            metadata={"plan": normalized_plan_code, "event_id": event_id,
                      "subscription_version": new_version},
            organization_id=org_id,
        )


async def _emit_plan_upgraded_event(
    db: AsyncSession,
    user_id: int,
    plan_code: str,
    subscription_version: int = 0,
) -> None:
    """
    Notify clients via the Outbox pattern.
    Inserts a notification event into BillingOutbox, which is later picked up
    by NotificationWorker to broadcast via WebSockets.
    """
    import logging
    import uuid
    from services.billing_outbox import enqueue_outbox
    
    _log = logging.getLogger(__name__)
    try:
        payload = {
            "type": "user.plan.upgraded",
            "user_id": str(user_id),
            "plan_code": plan_code,
            "subscription_version": subscription_version,
            "is_pro": plan_code not in ("free",),
        }
        
        await enqueue_outbox(
            db=db,
            aggregate_type="notification",
            aggregate_id=str(uuid.uuid4()),
            payload=payload
        )
        _log.info("_emit_plan_upgraded_event: inserted into BillingOutbox user_id=%s plan=%s", user_id, plan_code)
    except Exception as exc:  # noqa: BLE001
        _log.warning("_emit_plan_upgraded_event failed user_id=%s: %s", user_id, exc)

@router.post("/webhook/stripe")
async def stripe_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Stripe webhook (legacy /api/billing path).
    Delegates to StripeWebhookProcessor for currency-aware global activation.
    """
    _verify_webhook_source_ip(request, "stripe")
    raw_body = await request.body()
    event_id = _verify_stripe_request(request, raw_body)

    webhook_lock = await _acquire_webhook_lock(db, "stripe", event_id)

    try:
        from services.payments.webhook_processors import StripeWebhookProcessor

        event: Dict[str, Any] = json.loads(raw_body.decode("utf-8") or "{}")
        processor = StripeWebhookProcessor()
        result = await processor.process(db, event, event_id)

        webhook_lock.status = "completed"
        await db.commit()
        return {"status": "received", "provider": "stripe", **result}
    except HTTPException as exc:
        webhook_lock.status = "failed"
        webhook_lock.error_msg = str(exc.detail)
        # BILL-M2 SECURITY FIX: Never store raw payment event body in DB.
        # Store only a non-PII fingerprint for debugging.
        try:
            _fp = json.loads(raw_body.decode("utf-8") or "{}")
            webhook_lock.payload = {
                "_redacted": True,
                "type": _fp.get("type"),
                "created": _fp.get("created"),
                "body_bytes": len(raw_body),
            }
        except Exception:
            webhook_lock.payload = {"_redacted": True, "body_bytes": len(raw_body)}
        await db.commit()
        raise
    except Exception as exc:
        webhook_lock.status = "failed"
        webhook_lock.error_msg = str(exc)
        try:
            _fp = json.loads(raw_body.decode("utf-8") or "{}")
            webhook_lock.payload = {
                "_redacted": True,
                "type": _fp.get("type"),
                "created": _fp.get("created"),
                "body_bytes": len(raw_body),
            }
        except Exception:
            webhook_lock.payload = {"_redacted": True, "body_bytes": len(raw_body)}
        await db.commit()
        raise exc


@router.post("/webhook/razorpay")
async def razorpay_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    _verify_webhook_source_ip(request, "razorpay")
    raw_body = await request.body()
    event_id = _verify_razorpay_request(request, raw_body)
    
    webhook_lock = await _acquire_webhook_lock(db, "razorpay", event_id)

    try:
        event: Dict[str, Any] = json.loads(raw_body.decode("utf-8") or "{}")
        event_type = event.get("event", "")
        gov = GovernanceService(db)

        if event_type == "payment.captured":
            payload_data = event.get("payload", {}).get("payment", {}).get("entity", {})
            notes = payload_data.get("notes", {})
            user_id = notes.get("user_id")
            plan_code = notes.get("plan_code")
            amount = payload_data.get("amount", 0)
            if user_id and plan_code:
                # amount verification
                country = notes.get("country", "IN")
                region = notes.get("region")
                gstin = notes.get("gstin")
                tax_breakdown = None
                try:
                    plan = await _resolve_plan(db, plan_code)
                except HTTPException:
                    plan = None
                if plan:
                    from decimal import Decimal
                    from services.tax_service import get_tax_service
                    subtotal_inr = Decimal(_resolve_checkout_amount_paise(plan)) / Decimal("100")
                    tax_breakdown = get_tax_service().calculate(
                        subtotal=subtotal_inr, country=country, region=region, customer_gstin=gstin
                    )
                    expected_amount = int(tax_breakdown.total * Decimal("100"))
                    if abs(amount - expected_amount) > 1:
                        webhook_lock.status = "rejected"
                        await db.commit()
                        raise HTTPException(status_code=400, detail="Amount mismatch")

                await _atomic_process_webhook_upgrade(db, gov, int(user_id), plan_code, "razorpay", event_id, amount / 100.0, tax_breakdown)
        elif event_type in ["subscription.charged", "subscription.halted", "subscription.cancelled"]:
            sub_entity = event.get("payload", {}).get("subscription", {}).get("entity", {})
            notes = sub_entity.get("notes", {})
            user_id = notes.get("user_id")
            plan_code = notes.get("plan_code")
            normalized_plan_code = _normalize_plan_code(plan_code)

            if user_id:
                sub = await gov.get_or_create_subscription(int(user_id))

                if event_type == "subscription.charged":
                    if normalized_plan_code:
                        amount = sub_entity.get("amount", 0)
                        # P1-1 FIX: Apply the same amount verification as payment.captured.
                        # Previously missing — subscription.charged was not amount-verified.
                        # BILL-C1 FIX: Hard-reject when the plan code cannot be resolved.
                        # Previously a silent None check allowed free activation with unknown plans.
                        try:
                            charge_plan = await _resolve_plan(db, normalized_plan_code)
                        except HTTPException:
                            import logging as _log_billing
                            _log_billing.getLogger(__name__).error(
                                "subscription.charged: unknown plan_code=%s event_id=%s — rejecting webhook",
                                normalized_plan_code, event_id,
                            )
                            webhook_lock.status = "rejected"
                            await db.commit()
                            raise HTTPException(
                                status_code=400,
                                detail=f"Unknown plan code in subscription.charged webhook: {normalized_plan_code}"
                            )

                        from decimal import Decimal
                        from services.tax_service import get_tax_service
                        sub_tax = get_tax_service().calculate(
                            subtotal=Decimal(_resolve_checkout_amount_paise(charge_plan)) / Decimal("100"),
                            country=notes.get("country", "IN"),
                            region=notes.get("region"),
                            customer_gstin=notes.get("gstin"),
                        )
                        expected_charged = int(sub_tax.total * Decimal("100"))
                        if abs(amount - expected_charged) > 1:
                            import logging as _logging
                            _logging.getLogger(__name__).error(
                                "subscription.charged amount mismatch: got=%s expected=%s event_id=%s",
                                amount, expected_charged, event_id,
                            )
                            webhook_lock.status = "rejected"
                            await db.commit()
                            raise HTTPException(status_code=400, detail="Amount mismatch in subscription.charged")
                        await _atomic_process_webhook_upgrade(
                            db, gov, int(user_id), normalized_plan_code,
                            "razorpay", event_id, amount / 100.0, None
                        )
                else:
                    # subscription.halted or subscription.cancelled
                    sub.active = False
                    # SEC-C2 FIX: Immediately invalidate the plan cache on deactivation.
                    # Previously only upgrades invalidated the cache, allowing up to
                    # PLAN_CACHE_TTL seconds of post-cancellation premium feature access.
                    await db.commit()
                    await invalidate_plan_cache(str(user_id))

                await gov.add_audit_log(
                    int(user_id),
                    f"razorpay_{event_type}",
                    "subscription",
                    metadata={"plan": normalized_plan_code, "status": sub.active, "event_id": event_id},
                    organization_id=await _get_primary_org_id(db, int(user_id)),
                )

        webhook_lock.status = "completed"
        await db.commit()
        return {"status": "received", "provider": "razorpay", "event_type": event_type}
    except HTTPException as exc:
        webhook_lock.status = "failed"
        webhook_lock.error_msg = str(exc.detail)
        # BILL-M2 SECURITY FIX: Never store the raw webhook payload in the DB.
        # Payment bodies may contain PII (customer name, email, metadata).
        # Store only a non-PII fingerprint for debugging instead.
        try:
            _fp_event = json.loads(raw_body.decode("utf-8") or "{}")
            webhook_lock.payload = {
                "_redacted": True,
                "event": _fp_event.get("event"),
                "created_at": _fp_event.get("created_at"),
                "body_bytes": len(raw_body),
            }
        except Exception:
            webhook_lock.payload = {"_redacted": True, "body_bytes": len(raw_body)}
        await db.commit()
        raise exc
    except Exception as e:
        webhook_lock.status = "failed"
        webhook_lock.error_msg = str(e)
        try:
            _fp_event = json.loads(raw_body.decode("utf-8") or "{}")
            webhook_lock.payload = {
                "_redacted": True,
                "event": _fp_event.get("event"),
                "created_at": _fp_event.get("created_at"),
                "body_bytes": len(raw_body),
            }
        except Exception:
            webhook_lock.payload = {"_redacted": True, "body_bytes": len(raw_body)}
        await db.commit()
        raise e

@router.post("/reconcile")
async def reconcile_billing(
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
    mfa_payload: Dict[str, Any] = Depends(require_mfa),
):
    # Verify the user is an admin/owner for their org
    membership = await get_org_membership(db, current_user_id)
    if not membership or membership.role not in ["admin", "owner"]:
        raise HTTPException(status_code=403, detail="Not authorized to reconcile billing")

    org_id = membership.organization_id

    # Find ledgers that are billed but not reconciled
    ledgers_result = await db.execute(
        select(BillingLedger).filter(
            BillingLedger.organization_id == org_id,
            BillingLedger.status == "billed"
        )
    )
    ledgers = ledgers_result.scalars().all()

    reconciled_count = 0
    mismatch_count = 0

    for ledger in ledgers:
        # Check if billed_amount matches total_estimated_cost_inr 
        # (in a real system, there may be taxes/proration, but we check if they roughly match or are within tolerance)
        tolerance = max(1.0, float(ledger.billed_amount_inr or 0) * 0.005)  # max(1 INR, 0.5%)
        if abs(ledger.billed_amount_inr - ledger.total_estimated_cost_inr) <= tolerance:
            ledger.status = "reconciled"
            reconciled_count += 1
        else:
            ledger.status = "mismatch"
            mismatch_count += 1
            
        await GovernanceService(db).add_audit_log(
            current_user_id,
            "billing_reconciliation",
            "billing_ledger",
            resource_id=str(ledger.id),
            metadata={
                "status": ledger.status,
                "billed": ledger.billed_amount_inr,
                "usage": ledger.total_estimated_cost_inr
            },
            organization_id=org_id,
        )

    await db.commit()
    return {
        "status": "success",
        "reconciled": reconciled_count,
        "mismatches": mismatch_count
    }
