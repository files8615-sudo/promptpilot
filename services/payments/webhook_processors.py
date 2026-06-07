"""
Webhook Processors — Replay-Safe, Exactly-Once Webhook Handling

Processes webhook events from both Razorpay and Stripe.
Extracts payment/subscription data and delegates to PaymentOrchestrator.

Guarantees:
  - Replay safety: DB lock + UNIQUE constraint blocks duplicate processing
  - Signature verification before any state mutation
  - Dead letter: failed webhooks stored with error + retry count
  - All events written to audit log

Supported events:
  Razorpay:
    - payment.captured
    - subscription.charged
    - subscription.halted
    - subscription.cancelled
    - refund.created

  Stripe:
    - checkout.session.completed
    - payment_intent.succeeded
    - payment_intent.payment_failed
    - invoice.paid
    - customer.subscription.updated
    - customer.subscription.deleted
    - charge.dispute.created
"""
from __future__ import annotations

import json
import logging
from decimal import Decimal
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from services.payments.payment_orchestrator import get_payment_orchestrator

logger = logging.getLogger(__name__)

async def _verify_user_exists(db: AsyncSession, user_id: str) -> bool:
    if not user_id:
        return False
    from database.models import User
    from sqlalchemy import select as sa_select
    try:
        res = await db.execute(sa_select(User).where(User.id == int(user_id)).limit(1))
        return res.scalar_one_or_none() is not None
    except Exception:
        return False


# ── Razorpay Webhook Processor ─────────────────────────────────────────────

class RazorpayWebhookProcessor:
    """
    Process Razorpay webhook events after signature verification.
    Each handler is idempotent — safe to call multiple times.
    """

    async def process(self, db: AsyncSession, event: dict, event_id: str) -> dict:
        event_type = event.get("event", "")
        handlers = {
            "payment.captured":       self._handle_payment_captured,
            "subscription.charged":   self._handle_subscription_charged,
            "subscription.halted":    self._handle_subscription_halted,
            "subscription.cancelled": self._handle_subscription_cancelled,
            "refund.created":         self._handle_refund_created,
        }
        handler = handlers.get(event_type)
        if not handler:
            logger.info("RazorpayWebhookProcessor: ignoring event=%s", event_type)
            return {"status": "ignored", "event_type": event_type}

        try:
            return await handler(db, event, event_id)
        except HTTPException:
            raise
        except Exception as exc:
            logger.error("RazorpayWebhookProcessor: event=%s failed: %s", event_type, exc)
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    async def _handle_payment_captured(
        self, db: AsyncSession, event: dict, event_id: str
    ) -> dict:
        entity = event.get("payload", {}).get("payment", {}).get("entity", {})
        notes  = entity.get("notes", {})

        user_id    = notes.get("user_id")
        plan_code  = notes.get("plan_code")
        amount_paise = int(entity.get("amount", 0))
        country    = notes.get("country", "IN")
        billing_state = notes.get("billing_state")
        gstin      = notes.get("gstin")

        if not user_id or not plan_code:
            logger.warning("payment.captured: missing user_id or plan_code in notes")
            return {"status": "skipped", "reason": "missing_metadata"}

        if not await _verify_user_exists(db, user_id):
            logger.warning("payment.captured: user_id %s not found in DB", user_id)
            return {"status": "skipped", "reason": "invalid_user"}

        # Calculate tax breakdown
        tax_breakdown = self._compute_tax(
            amount_paise / 100, country, billing_state, gstin
        )

        orchestrator = get_payment_orchestrator()
        result = await orchestrator.confirm_payment(
            db=db,
            user_id=user_id,
            plan_code=plan_code,
            provider="razorpay",
            provider_payment_id=entity.get("id", event_id),
            amount=Decimal(str(amount_paise / 100)),
            currency="INR",
            tax_breakdown=tax_breakdown,
        )
        await db.commit()

        # FIX-GAP1: Flush plan cache so new plan is served on next request.
        # downgrade_to=None → delete only, let DB resolve the upgraded plan.
        from services.plan_enforcement import invalidate_plan_cache
        await invalidate_plan_cache(str(user_id), downgrade_to=None)

        return {
            "status":   "processed",
            "event":    "payment.captured",
            "user_id":  user_id,
            "plan":     plan_code,
            "energy":   result.energy_credited,
            "invoice":  result.invoice_number,
        }

    async def _handle_subscription_charged(
        self, db: AsyncSession, event: dict, event_id: str
    ) -> dict:
        sub_entity = event.get("payload", {}).get("subscription", {}).get("entity", {})
        pay_entity = event.get("payload", {}).get("payment", {}).get("entity", {})
        notes      = sub_entity.get("notes", {})

        user_id   = notes.get("user_id")
        plan_code = notes.get("plan_code")
        amount    = int(pay_entity.get("amount", 0)) / 100

        if not user_id:
            return {"status": "skipped", "reason": "missing_user_id"}

        if not await _verify_user_exists(db, user_id):
            logger.warning("subscription.charged: user_id %s not found in DB", user_id)
            return {"status": "skipped", "reason": "invalid_user"}

        orchestrator = get_payment_orchestrator()
        result = await orchestrator.process_subscription_renewal(
            db=db,
            user_id=user_id,
            plan_code=plan_code or "pro",
            provider="razorpay",
            provider_payment_id=pay_entity.get("id", event_id),
            amount=Decimal(str(amount)),
            currency="INR",
        )
        await db.commit()

        # FIX-GAP1: Flush plan cache so renewed plan is served immediately.
        # downgrade_to=None → delete only, let DB resolve the renewed plan.
        from services.plan_enforcement import invalidate_plan_cache
        await invalidate_plan_cache(str(user_id), downgrade_to=None)

        return {
            "status":  "processed",
            "event":   "subscription.charged",
            "user_id": user_id,
            "plan":    plan_code,
            "energy":  result.energy_credited,
        }

    async def _handle_subscription_halted(
        self, db: AsyncSession, event: dict, event_id: str
    ) -> dict:
        return await self._deactivate_subscription(db, event, "halted", event_id)

    async def _handle_subscription_cancelled(
        self, db: AsyncSession, event: dict, event_id: str
    ) -> dict:
        return await self._deactivate_subscription(db, event, "cancelled", event_id)

    async def _handle_refund_created(
        self, db: AsyncSession, event: dict, event_id: str
    ) -> dict:
        entity   = event.get("payload", {}).get("refund", {}).get("entity", {})
        pay_id   = entity.get("payment_id", "")
        amount   = int(entity.get("amount", 0)) / 100
        notes    = entity.get("notes", {})
        user_id  = notes.get("user_id", "")

        if not user_id or not pay_id:
            return {"status": "skipped", "reason": "missing_metadata"}

        orchestrator = get_payment_orchestrator()
        result = await orchestrator.issue_refund(
            db=db,
            user_id=user_id,
            provider_payment_id=pay_id,
            amount=Decimal(str(amount)),
            reason=notes.get("reason", "customer_request"),
            requested_by=f"webhook:razorpay",
        )
        await db.commit()

        return {
            "status":    "processed",
            "event":     "refund.created",
            "user_id":   user_id,
            "refund_id": result.refund_id,
        }

    async def _deactivate_subscription(
        self, db: AsyncSession, event: dict, reason: str, event_id: str
    ) -> dict:
        sub_entity = event.get("payload", {}).get("subscription", {}).get("entity", {})
        notes      = sub_entity.get("notes", {})
        user_id    = notes.get("user_id")

        if not user_id:
            return {"status": "skipped", "reason": "missing_user_id"}

        from database.models import Subscription
        from sqlalchemy import select
        # G-PAY-2 FIX: Use scalars().all() instead of scalar_one_or_none() to
        # deactivate ALL active subscription rows for this user, covering edge
        # cases where a race condition during upgrade created duplicate rows.
        sub_result = await db.execute(
            select(Subscription)
            .where(Subscription.user_id == int(user_id), Subscription.active == True)
            .with_for_update()
        )
        subs = sub_result.scalars().all()
        for sub in subs:
            sub.active = False
        await db.commit()

        from services.plan_enforcement import invalidate_plan_cache
        await invalidate_plan_cache(str(user_id))

        logger.info("Subscription deactivated: user=%s reason=%s", user_id, reason)
        return {"status": "processed", "event": f"subscription.{reason}", "user_id": user_id}

    @staticmethod
    def _compute_tax(amount_inr: float, country: str, region: Optional[str], gstin: Optional[str]):
        try:
            from services.tax_service import get_tax_service
            from decimal import Decimal
            return get_tax_service().calculate(
                subtotal=Decimal(str(amount_inr)),
                country=country, region=region, customer_gstin=gstin,
            )
        except Exception:
            return None


# ── Stripe Webhook Processor ───────────────────────────────────────────────

class StripeWebhookProcessor:
    """
    Process Stripe webhook events after signature verification.
    Each handler is idempotent — safe to call multiple times.
    """

    async def process(self, db: AsyncSession, event: dict, event_id: str) -> dict:
        event_type = event.get("type", "")
        handlers = {
            "checkout.session.completed":    self._handle_checkout_completed,
            "payment_intent.succeeded":      self._handle_payment_intent_succeeded,
            "payment_intent.payment_failed": self._handle_payment_failed,
            "invoice.paid":                  self._handle_invoice_paid,
            "customer.subscription.updated": self._handle_subscription_updated,
            "customer.subscription.deleted": self._handle_subscription_deleted,
            "charge.dispute.created":        self._handle_dispute_created,
        }
        handler = handlers.get(event_type)
        if not handler:
            logger.info("StripeWebhookProcessor: ignoring event=%s", event_type)
            return {"status": "ignored", "event_type": event_type}

        try:
            return await handler(db, event, event_id)
        except HTTPException:
            raise
        except Exception as exc:
            logger.error("StripeWebhookProcessor: event=%s failed: %s", event_type, exc)
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    async def _handle_checkout_completed(
        self, db: AsyncSession, event: dict, event_id: str
    ) -> dict:
        obj       = event.get("data", {}).get("object", {})
        meta      = obj.get("metadata", {})
        user_id   = meta.get("user_id")
        plan_code = meta.get("plan_code")
        currency  = obj.get("currency", "usd").upper()
        amount    = Decimal(str(obj.get("amount_total", 0))) / 100

        if not user_id or not plan_code:
            return {"status": "skipped", "reason": "missing_metadata"}

        if not await _verify_user_exists(db, user_id):
            logger.warning("checkout.session.completed: user_id %s not found in DB", user_id)
            return {"status": "skipped", "reason": "invalid_user"}

        orchestrator = get_payment_orchestrator()
        result = await orchestrator.confirm_payment(
            db=db, user_id=user_id, plan_code=plan_code,
            provider="stripe",
            provider_payment_id=obj.get("payment_intent", event_id),
            amount=amount, currency=currency,
        )
        await db.commit()

        # FIX-GAP1: Flush plan cache so new plan is served on next request.
        # downgrade_to=None → delete only, let DB resolve the upgraded plan.
        from services.plan_enforcement import invalidate_plan_cache
        await invalidate_plan_cache(str(user_id), downgrade_to=None)

        return {
            "status":  "processed",
            "event":   "checkout.session.completed",
            "user_id": user_id,
            "plan":    plan_code,
            "energy":  result.energy_credited,
            "invoice": result.invoice_number,
        }

    async def _handle_payment_intent_succeeded(
        self, db: AsyncSession, event: dict, event_id: str
    ) -> dict:
        obj       = event.get("data", {}).get("object", {})
        meta      = obj.get("metadata", {})
        user_id   = meta.get("user_id")
        plan_code = meta.get("plan_code")

        if not user_id or not plan_code:
            # Could be from checkout.session — already handled there
            return {"status": "skipped", "reason": "no_plan_metadata"}

        if not await _verify_user_exists(db, user_id):
            logger.warning("payment_intent.succeeded: user_id %s not found in DB", user_id)
            return {"status": "skipped", "reason": "invalid_user"}

        currency = obj.get("currency", "usd").upper()
        amount   = Decimal(str(obj.get("amount_received", 0))) / 100

        orchestrator = get_payment_orchestrator()
        result = await orchestrator.confirm_payment(
            db=db, user_id=user_id, plan_code=plan_code,
            provider="stripe",
            provider_payment_id=obj["id"],
            amount=amount, currency=currency,
        )
        await db.commit()

        # G-PAY-1 FIX: Flush plan cache so the upgraded plan is enforced
        # immediately on the next request instead of waiting for the 120-second
        # TTL to expire.  downgrade_to=None → delete only, let DB resolve
        # the upgraded plan on the next request.
        from services.plan_enforcement import invalidate_plan_cache
        await invalidate_plan_cache(str(user_id), downgrade_to=None)

        return {
            "status":  "processed",
            "event":   "payment_intent.succeeded",
            "user_id": user_id,
            "plan":    plan_code,
        }

    async def _handle_payment_failed(
        self, db: AsyncSession, event: dict, event_id: str
    ) -> dict:
        obj     = event.get("data", {}).get("object", {})
        meta    = obj.get("metadata", {})
        user_id = meta.get("user_id")

        if user_id:
            # Emit WS notification about failed payment
            try:
                from services.websocket.billing_ws_broadcaster import get_ws_broadcaster
                await get_ws_broadcaster().send_billing_updated(
                    user_id=user_id,
                    update_kind="payment_failed",
                    plan_code=meta.get("plan_code", ""),
                )
            except Exception:
                pass

        logger.warning("Stripe payment_intent.payment_failed user=%s intent=%s", user_id, obj.get("id"))
        return {"status": "logged", "event": "payment_intent.payment_failed"}

    async def _handle_invoice_paid(
        self, db: AsyncSession, event: dict, event_id: str
    ) -> dict:
        """
        Handles Stripe ``invoice.paid`` events, which fire for EVERY successful
        charge on a subscription — including renewals.

        One-time purchases are handled by ``checkout.session.completed`` and
        ``payment_intent.succeeded``.  Those events attach ``plan_code`` and
        ``user_id`` to the PaymentIntent/Session metadata.  Subscription
        renewal invoices do NOT go through a Checkout Session, so this is
        the only reliable place to credit the wallet for recurring billing.

        Guard:  We skip billing_reason == "subscription_create" to avoid
        double-crediting the first payment that is also handled by
        checkout.session.completed.
        """
        obj             = event.get("data", {}).get("object", {})
        meta            = obj.get("metadata", {})
        customer        = obj.get("customer")
        amount_paid     = Decimal(str(obj.get("amount_paid", 0))) / 100
        currency        = obj.get("currency", "usd").upper()
        sub_id          = obj.get("subscription")
        billing_reason  = obj.get("billing_reason", "")
        payment_intent  = obj.get("payment_intent", event_id)

        if not customer:
            return {"status": "skipped", "reason": "no_customer"}

        # Skip the very first charge — checkout.session.completed handles it.
        if billing_reason == "subscription_create":
            logger.info(
                "invoice.paid: skipping subscription_create (handled by "
                "checkout.session.completed) customer=%s",
                customer,
            )
            return {"status": "skipped", "reason": "subscription_create_handled_elsewhere"}

        # For renewals, resolve user_id and plan_code from invoice metadata
        # or from the subscription metadata on the Stripe subscription object.
        user_id   = meta.get("user_id")
        plan_code = meta.get("plan_code")

        # Fallback: look up the user by stripe_customer_id in our DB.
        if not user_id:
            from sqlalchemy import select as sa_select
            from database.models import User
            try:
                res = await db.execute(
                    sa_select(User).where(User.stripe_customer_id == customer).limit(1)
                )
                user_row = res.scalar_one_or_none()
                if user_row:
                    user_id = str(user_row.id)
                    # Resolve active plan from subscription table
                    from database.models import Subscription, Plan
                    sub_res = await db.execute(
                        sa_select(Subscription, Plan)
                        .join(Plan, Plan.id == Subscription.plan_id)
                        .where(Subscription.user_id == int(user_id), Subscription.active == True)
                        .limit(1)
                    )
                    sub_row = sub_res.first()
                    if sub_row:
                        plan_code = sub_row.Plan.code
            except Exception as exc:
                logger.warning(
                    "invoice.paid: could not resolve user for customer=%s: %s",
                    customer, exc,
                )

        if not user_id or not plan_code:
            logger.warning(
                "invoice.paid: could not resolve user_id or plan_code for "
                "customer=%s sub=%s — skipping wallet credit",
                customer, sub_id,
            )
            return {"status": "skipped", "reason": "unresolvable_metadata"}

        orchestrator = get_payment_orchestrator()
        result = await orchestrator.process_subscription_renewal(
            db=db,
            user_id=user_id,
            plan_code=plan_code,
            provider="stripe",
            provider_payment_id=payment_intent,
            amount=amount_paid,
            currency=currency,
        )
        await db.commit()

        # FIX-GAP1: Flush plan cache so renewal plan is served on next request.
        # downgrade_to=None → delete only, let DB resolve the renewed plan.
        from services.plan_enforcement import invalidate_plan_cache
        await invalidate_plan_cache(str(user_id), downgrade_to=None)

        logger.info(
            "invoice.paid: renewal credited user=%s plan=%s energy=%d invoice=%s",
            user_id, plan_code, result.energy_credited, result.invoice_number,
        )
        return {
            "status":  "processed",
            "event":   "invoice.paid",
            "user_id": user_id,
            "plan":    plan_code,
            "energy":  result.energy_credited,
            "invoice": result.invoice_number,
        }

    async def _handle_subscription_updated(
        self, db: AsyncSession, event: dict, event_id: str
    ) -> dict:
        obj     = event.get("data", {}).get("object", {})
        meta    = obj.get("metadata", {})
        user_id = meta.get("user_id")
        status  = obj.get("status")

        if user_id and status == "past_due":
            try:
                from services.websocket.billing_ws_broadcaster import get_ws_broadcaster
                await get_ws_broadcaster().send_billing_updated(
                    user_id=user_id,
                    update_kind="subscription_past_due",
                    plan_code=meta.get("plan_code", ""),
                )
            except Exception:
                pass

        logger.info("customer.subscription.updated: user=%s status=%s", user_id, status)

        # FIX-GAP1: Always flush plan cache on subscription updates so plan
        # changes (upgrades, downgrades, reactivations) take effect immediately.
        # downgrade_to=None → delete only; the next request fetches the correct
        # plan from DB (which may be an upgrade, downgrade, or reactivation).
        if user_id:
            from services.plan_enforcement import invalidate_plan_cache
            await invalidate_plan_cache(str(user_id), downgrade_to=None)

        return {"status": "logged", "event": "customer.subscription.updated"}

    async def _handle_subscription_deleted(
        self, db: AsyncSession, event: dict, event_id: str
    ) -> dict:
        obj     = event.get("data", {}).get("object", {})
        meta    = obj.get("metadata", {})
        user_id = meta.get("user_id")

        if not user_id:
            return {"status": "skipped", "reason": "no_user_id"}

        from database.models import Subscription
        from sqlalchemy import select
        # G-PAY-2 FIX: Use scalars().all() to deactivate ALL active subscription
        # rows, not just the first one, covering race-condition duplicate rows.
        sub_result = await db.execute(
            select(Subscription)
            .where(Subscription.user_id == int(user_id), Subscription.active == True)
            .with_for_update()
        )
        subs = sub_result.scalars().all()
        for sub in subs:
            sub.active = False
        await db.commit()

        from services.plan_enforcement import invalidate_plan_cache
        await invalidate_plan_cache(str(user_id))

        logger.info("Stripe subscription deleted: user=%s", user_id)
        return {"status": "processed", "event": "customer.subscription.deleted"}

    async def _handle_dispute_created(
        self, db: AsyncSession, event: dict, event_id: str
    ) -> dict:
        """
        Handles Stripe ``charge.dispute.created`` (chargebacks).

        Actions taken immediately and automatically:
          1. Suspends the user's subscription (active = False).
          2. Debits the user's energy wallet by the full plan energy amount.
          3. Invalidates the entitlement / plan cache.
          4. Emits a WebSocket notification to the user.
          5. Logs a CRITICAL message for ops / PagerDuty escalation.

        This prevents a user who fraudulently disputes a charge from
        retaining their AI credits and active subscription.
        """
        obj        = event.get("data", {}).get("object", {})
        charge_id  = obj.get("charge", "")
        amount     = Decimal(str(obj.get("amount", 0))) / 100
        reason     = obj.get("reason", "unknown")
        meta       = obj.get("metadata", {})
        user_id    = meta.get("user_id")

        logger.critical(
            "CHARGEBACK CREATED: charge=%s amount=%s reason=%s user=%s — "
            "suspending subscription and debiting wallet",
            charge_id, amount, reason, user_id,
        )

        if not user_id:
            # Attempt to resolve user_id from the charge's payment intent metadata.
            logger.warning(
                "charge.dispute.created: no user_id in metadata for charge=%s; "
                "manual review required — cannot auto-suspend",
                charge_id,
            )
            return {
                "status":    "alerted_no_user",
                "event":     "charge.dispute.created",
                "charge_id": charge_id,
                "amount":    str(amount),
                "reason":    reason,
            }

        suspended_energy = 0

        # ── 1. Suspend subscription ───────────────────────────────────────
        try:
            from database.models import Subscription, Plan
            from sqlalchemy import select as sa_select

            sub_res = await db.execute(
                sa_select(Subscription, Plan)
                .join(Plan, Plan.id == Subscription.plan_id)
                .where(
                    Subscription.user_id == int(user_id),
                    Subscription.active == True,
                )
                .with_for_update()
                .limit(1)
            )
            row = sub_res.first()
            if row:
                row.Subscription.active = False
                # Record the plan's energy points so we can debit the wallet.
                from services.pricing.regional_pricing import PLAN_REGISTRY
                plan_cfg = PLAN_REGISTRY.get(row.Plan.code, {})
                suspended_energy = plan_cfg.get("energy_points", 0)

            await db.flush()
        except Exception as exc:
            logger.error(
                "charge.dispute.created: subscription suspension failed for "
                "user=%s: %s",
                user_id, exc,
            )

        # ── 2. Debit energy wallet ────────────────────────────────────────
        if suspended_energy > 0:
            try:
                from decimal import Decimal as _Dec
                from services.wallet_service import get_wallet_service
                await get_wallet_service().debit_cache(
                    db=db,
                    user_id=user_id,
                    amount=_Dec(str(suspended_energy)),
                    check_available=False,   # Force debit even if balance < amount
                )
            except Exception as exc:
                logger.error(
                    "charge.dispute.created: wallet debit failed for user=%s: %s",
                    user_id, exc,
                )

        # ── 3. Invalidate entitlement cache ───────────────────────────────
        try:
            from services.plan_enforcement import invalidate_plan_cache
            await invalidate_plan_cache(str(user_id))
        except Exception:
            pass

        # ── 4. WebSocket notification to the user ─────────────────────────
        try:
            from services.websocket.billing_ws_broadcaster import get_ws_broadcaster
            await get_ws_broadcaster().send_billing_updated(
                user_id=user_id,
                update_kind="chargeback_suspension",
                plan_code="",
            )
        except Exception as exc:
            logger.warning(
                "charge.dispute.created: WS notify failed for user=%s: %s",
                user_id, exc,
            )

        await db.commit()

        # ── 5. Ops escalation (Slack / PagerDuty / OpsGenie) ─────────────────
        # G-PAY-3 FIX: Replace stub with a real non-blocking HTTP alert.
        # Set OPS_ALERT_WEBHOOK_URL in env to a Slack incoming-webhook URL,
        # PagerDuty Events v2 endpoint, or OpsGenie integration URL.
        # The request is fire-and-forget — chargeback processing is unaffected
        # if the alert call fails.
        logger.critical(
            "CHARGEBACK PROCESSED: charge=%s user=%s energy_debited=%d "
            "subscription_suspended=True",
            charge_id, user_id, suspended_energy,
        )
        try:
            import asyncio as _asyncio
            import os as _os
            _alert_url = _os.getenv("OPS_ALERT_WEBHOOK_URL", "")
            if _alert_url:
                async def _send_chargeback_alert():
                    try:
                        import httpx
                        payload = {
                            "text": (
                                f":rotating_light: *CHARGEBACK* charge=`{charge_id}` "
                                f"user=`{user_id}` amount=`{amount}` reason=`{reason}` "
                                f"energy_debited=`{suspended_energy}` "
                                f"subscription_suspended=`True`"
                            ),
                            "event_action": "trigger",
                            "payload": {
                                "summary": f"Stripe chargeback: charge={charge_id} user={user_id}",
                                "severity": "critical",
                                "source": "promptpilot-webhook",
                                "custom_details": {
                                    "charge_id": charge_id,
                                    "user_id": user_id,
                                    "amount": str(amount),
                                    "reason": reason,
                                    "energy_debited": suspended_energy,
                                },
                            },
                        }
                        async with httpx.AsyncClient(timeout=5.0) as client:
                            await client.post(_alert_url, json=payload)
                    except Exception as _exc:
                        logger.warning("chargeback alert HTTP call failed: %s", _exc)

                _asyncio.ensure_future(_send_chargeback_alert())
        except Exception as _exc:
            logger.warning("chargeback alert setup failed: %s", _exc)

        return {
            "status":              "processed",
            "event":               "charge.dispute.created",
            "charge_id":           charge_id,
            "amount":              str(amount),
            "reason":              reason,
            "user_id":             user_id,
            "subscription_suspended": True,
            "energy_debited":      suspended_energy,
        }
