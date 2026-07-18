"""
Razorpay Gateway Service — India-first payment adapter

Capabilities:
  - UPI Intent (GPay/PhonePe/Paytm deep-links)
  - UPI QR code generation
  - NetBanking, Cards
  - Subscriptions (auto-debit)
  - HMAC-SHA256 webhook verification (active + previous secret rotation)
  - Idempotent order creation
  - Instant wallet crediting on payment.captured
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from decimal import Decimal
from typing import Optional

from config.settings import get_settings

from services.payments.gateway_interface import (
    GatewayHealthStatus, GatewayOrder, GatewayPaymentResult,
    GatewayProvider, GatewaySubscription, PaymentGateway,
    PaymentStatus, RefundResult, SubscriptionStatus,
)

logger = logging.getLogger(__name__)

# SECURITY FIX: Migrate from os.getenv() to centralized Settings object
_settings = get_settings()

RAZORPAY_KEY_ID     = _settings.razorpay_key_id
RAZORPAY_KEY_SECRET = _settings.razorpay_key_secret
RAZORPAY_WEBHOOK_SECRET      = _settings.razorpay_webhook_secret
RAZORPAY_WEBHOOK_SECRET_PREV = _settings.get_env("RAZORPAY_WEBHOOK_SECRET_PREV", "")

# UPI deep-link base URIs
UPI_APPS = {
    "gpay":    "gpay://upi/pay",
    "phonepe": "phonepe://pay",
    "paytm":   "paytmupi://pay",
    "bhim":    "upi://pay",
}


def _razorpay_client():
    """Lazy-load razorpay SDK client."""
    try:
        import razorpay
        return razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))
    except ImportError:
        raise RuntimeError("razorpay SDK not installed. Run: pip install razorpay")


class RazorpayGateway(PaymentGateway):
    """
    Production Razorpay gateway adapter.
    All amounts in INR (Decimal). Internal API calls use paise (×100).
    """

    @property
    def provider(self) -> GatewayProvider:
        return GatewayProvider.RAZORPAY

    async def create_order(
        self,
        amount: Decimal,
        currency: str,
        idempotency_key: str,
        user_id: str,
        plan_code: str,
        metadata: Optional[dict] = None,
    ) -> GatewayOrder:
        """
        Create a Razorpay order.
        idempotency_key is stored in receipt field (max 40 chars).
        """
        if not RAZORPAY_KEY_ID:
            return self._dev_order(amount, currency)

        amount_paise = int(amount * 100)
        receipt = idempotency_key[:40]

        notes = {"user_id": user_id, "plan_code": plan_code}
        if metadata:
            notes.update({k: str(v)[:254] for k, v in metadata.items()})

        try:
            import asyncio
            client = _razorpay_client()
            loop = asyncio.get_event_loop()
            order = await loop.run_in_executor(
                None,
                lambda: client.order.create({
                    "amount":   amount_paise,
                    "currency": currency,
                    "receipt":  receipt,
                    "notes":    notes,
                })
            )
            return GatewayOrder(
                order_id=order["id"],
                provider=GatewayProvider.RAZORPAY,
                amount=amount,
                currency=currency,
                status=PaymentStatus.PENDING,
                gateway_meta={"razorpay_order": order},
            )
        except Exception as exc:
            logger.error("Razorpay create_order failed: %s", exc)
            raise

    async def capture_payment(
        self,
        order_id: str,
        payment_id: str,
        amount: Decimal,
        currency: str,
    ) -> GatewayPaymentResult:
        """Capture an authorized Razorpay payment."""
        if not RAZORPAY_KEY_ID:
            return self._dev_capture_result(payment_id, amount, currency)

        try:
            import asyncio
            client = _razorpay_client()
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                None,
                lambda: client.payment.capture(payment_id, int(amount * 100), {"currency": currency})
            )
            return GatewayPaymentResult(
                success=True,
                provider=GatewayProvider.RAZORPAY,
                provider_payment_id=result["id"],
                provider_order_id=order_id,
                amount=Decimal(str(result["amount"])) / 100,
                currency=currency,
                status=PaymentStatus.CAPTURED,
                gateway_meta=result,
            )
        except Exception as exc:
            logger.error("Razorpay capture failed payment_id=%s: %s", payment_id, exc)
            return GatewayPaymentResult(
                success=False,
                provider=GatewayProvider.RAZORPAY,
                provider_payment_id=payment_id,
                provider_order_id=order_id,
                amount=amount,
                currency=currency,
                status=PaymentStatus.FAILED,
                error_message=str(exc),
            )

    async def create_subscription(
        self,
        user_id: str,
        plan_code: str,
        gateway_plan_id: str,
        idempotency_key: str,
        metadata: Optional[dict] = None,
    ) -> GatewaySubscription:
        """Create a Razorpay recurring subscription."""
        if not RAZORPAY_KEY_ID:
            return GatewaySubscription(
                subscription_id=f"sub_DEV_{user_id}",
                provider=GatewayProvider.RAZORPAY,
                plan_id=gateway_plan_id,
                status=SubscriptionStatus.ACTIVE,
            )

        try:
            import asyncio
            client = _razorpay_client()
            notes = {"user_id": user_id, "plan_code": plan_code}
            if metadata:
                notes.update({k: str(v)[:254] for k, v in metadata.items()})

            loop = asyncio.get_event_loop()
            sub = await loop.run_in_executor(
                None,
                lambda: client.subscription.create({
                    "plan_id":        gateway_plan_id,
                    "total_count":    120,     # 10 years max
                    "notes":          notes,
                })
            )
            return GatewaySubscription(
                subscription_id=sub["id"],
                provider=GatewayProvider.RAZORPAY,
                plan_id=gateway_plan_id,
                status=SubscriptionStatus.ACTIVE,
                gateway_meta=sub,
            )
        except Exception as exc:
            logger.error("Razorpay create_subscription failed: %s", exc)
            raise

    async def cancel_subscription(
        self,
        subscription_id: str,
        cancel_at_period_end: bool = True,
    ) -> bool:
        if not RAZORPAY_KEY_ID:
            return True
        try:
            import asyncio
            client = _razorpay_client()
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                lambda: client.subscription.cancel(
                    subscription_id,
                    {"cancel_at_cycle_end": 1 if cancel_at_period_end else 0}
                )
            )
            return True
        except Exception as exc:
            logger.error("Razorpay cancel_subscription failed: %s", exc)
            return False

    async def issue_refund(
        self,
        payment_id: str,
        amount: Decimal,
        reason: str,
        idempotency_key: str,
    ) -> RefundResult:
        if not RAZORPAY_KEY_ID:
            return RefundResult(
                success=True, refund_id=f"rfnd_DEV_{idempotency_key[:12]}",
                amount=amount, currency="INR", provider=GatewayProvider.RAZORPAY,
            )
        try:
            import asyncio
            client = _razorpay_client()
            loop = asyncio.get_event_loop()
            refund = await loop.run_in_executor(
                None,
                lambda: client.payment.refund(payment_id, {
                    "amount": int(amount * 100),
                    "notes":  {"reason": reason, "idempotency_key": idempotency_key},
                })
            )
            return RefundResult(
                success=True,
                refund_id=refund["id"],
                amount=Decimal(str(refund["amount"])) / 100,
                currency="INR",
                provider=GatewayProvider.RAZORPAY,
            )
        except Exception as exc:
            logger.error("Razorpay refund failed payment_id=%s: %s", payment_id, exc)
            return RefundResult(
                success=False, refund_id="", amount=amount,
                currency="INR", provider=GatewayProvider.RAZORPAY,
                error_message=str(exc),
            )

    async def verify_webhook(self, payload: bytes, headers: dict) -> tuple[bool, str]:
        """
        Verify Razorpay HMAC-SHA256 webhook signature.
        Supports active + previous secret for zero-downtime rotation.
        Returns (is_valid, event_id).
        """
        sent_sig = headers.get("X-Razorpay-Signature", "")
        event_id = headers.get("X-Razorpay-Event-Id", "")

        if not event_id:
            # Fallback: SHA256 of body as event_id
            event_id = hashlib.sha256(payload).hexdigest()

        def _check(secret: str) -> bool:
            if not secret:
                return False
            expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
            return hmac.compare_digest(expected, sent_sig)

        is_valid = _check(RAZORPAY_WEBHOOK_SECRET) or _check(RAZORPAY_WEBHOOK_SECRET_PREV)
        return is_valid, event_id

    async def health_check(self) -> GatewayHealthStatus:
        if not RAZORPAY_KEY_ID:
            return GatewayHealthStatus(
                provider=GatewayProvider.RAZORPAY, is_healthy=True,
                latency_ms=0.0, error="DEV mode — no credentials",
            )
        t0 = time.monotonic()
        try:
            import asyncio
            client = _razorpay_client()
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, lambda: client.order.all({"count": 1}))
            latency = (time.monotonic() - t0) * 1000
            return GatewayHealthStatus(
                provider=GatewayProvider.RAZORPAY, is_healthy=True,
                latency_ms=latency, checked_at=time.time(),
            )
        except Exception as exc:
            return GatewayHealthStatus(
                provider=GatewayProvider.RAZORPAY, is_healthy=False,
                latency_ms=(time.monotonic() - t0) * 1000,
                error=str(exc), checked_at=time.time(),
            )

    async def get_payment(self, payment_id: str) -> Optional[GatewayPaymentResult]:
        if not RAZORPAY_KEY_ID:
            return None
        try:
            import asyncio
            client = _razorpay_client()
            loop = asyncio.get_event_loop()
            p = await loop.run_in_executor(None, lambda: client.payment.fetch(payment_id))
            status_map = {
                "captured": PaymentStatus.CAPTURED,
                "authorized": PaymentStatus.AUTHORIZED,
                "failed": PaymentStatus.FAILED,
                "refunded": PaymentStatus.REFUNDED,
            }
            return GatewayPaymentResult(
                success=p["status"] == "captured",
                provider=GatewayProvider.RAZORPAY,
                provider_payment_id=p["id"],
                provider_order_id=p.get("order_id"),
                amount=Decimal(str(p["amount"])) / 100,
                currency=p.get("currency", "INR"),
                status=status_map.get(p["status"], PaymentStatus.PENDING),
                gateway_meta=p,
            )
        except Exception as exc:
            logger.warning("Razorpay get_payment failed %s: %s", payment_id, exc)
            return None

    # ── UPI helpers ────────────────────────────────────────────────────────

    def generate_upi_intent(
        self,
        vpa: str,
        amount: Decimal,
        order_id: str,
        payee_name: str = "AgentPromte",
        app: str = "gpay",
    ) -> str:
        """
        Generate UPI deep-link for mobile app handoff.
        Returns URI that opens the UPI app directly.
        """
        base = UPI_APPS.get(app, UPI_APPS["bhim"])
        params = (
            f"?pa={vpa}&pn={payee_name}"
            f"&am={amount}&cu=INR&tn={order_id[:25]}"
        )
        return base + params

    async def generate_upi_qr(
        self,
        amount: Decimal,
        order_id: str,
        description: str = "Payment",
    ) -> Optional[str]:
        """
        Generate a Razorpay payment QR code URL.
        Returns image URL from Razorpay or None on failure.
        """
        if not RAZORPAY_KEY_ID:
            return f"data:image/svg+xml,QR-DEV-{order_id}"
        try:
            import asyncio
            client = _razorpay_client()
            loop = asyncio.get_event_loop()
            qr = await loop.run_in_executor(
                None,
                lambda: client.qrcode.create({
                    "type":         "bharat_qr",
                    "name":         description,
                    "usage":        "single_use",
                    "fixed_amount": True,
                    "payment_amount": int(amount * 100),
                    "description":  description,
                })
            )
            return qr.get("image_url")
        except Exception as exc:
            logger.warning("Razorpay QR generation failed: %s", exc)
            return None

    # ── Dev stubs ─────────────────────────────────────────────────────────

    def _dev_order(self, amount: Decimal, currency: str) -> GatewayOrder:
        return GatewayOrder(
            order_id=f"order_DEV_{int(amount * 100)}",
            provider=GatewayProvider.RAZORPAY,
            amount=amount, currency=currency,
            status=PaymentStatus.PENDING,
            gateway_meta={"mode": "development"},
        )

    def _dev_capture_result(
        self, payment_id: str, amount: Decimal, currency: str
    ) -> GatewayPaymentResult:
        return GatewayPaymentResult(
            success=True, provider=GatewayProvider.RAZORPAY,
            provider_payment_id=payment_id, provider_order_id=None,
            amount=amount, currency=currency,
            status=PaymentStatus.CAPTURED,
            gateway_meta={"mode": "development"},
        )
