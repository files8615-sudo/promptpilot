"""
Top-up Service — Prepaid Energy Credit Flows

Handles one-time energy top-up purchases (non-subscription).
Top-ups credit the energy wallet immediately upon payment confirmation.

Flow:
  1. Frontend calls POST /billing/topup/initiate
  2. Backend creates Razorpay/Stripe order and returns order_id
  3. User completes payment in checkout UI
  4. Webhook delivers payment confirmation
  5. Backend idempotently credits energy wallet (financial_ledger + energy_ledger)
  6. WebSocket billing.updated event pushed

Idempotency:
  - provider_payment_id is UNIQUE in financial_ledger
  - Duplicate webhook = INSERT conflict = silent no-op
  - Energy credit check: energy_ledger for same provider_payment_id

Top-up tiers (canonical):
  - topup_standard: $5 / ₹249 → 2,000 energy points
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

# Top-up catalog (mirrors PLAN_REGISTRY for topups)
TOPUP_CATALOG: dict[str, dict] = {
    "topup_standard": {
        "name": "Top-up (2,000 pts)",
        "price_inr": Decimal("249.00"),
        "price_usd": Decimal("5.00"),
        "energy_points": 2000,
        "expiry_days": 365,         # credits expire in 1 year
    },
    "topup_large": {
        "name": "Top-up (6,000 pts)",
        "price_inr": Decimal("699.00"),
        "price_usd": Decimal("14.00"),
        "energy_points": 6000,
        "expiry_days": 365,
    },
}


@dataclass
class TopupInitiateResult:
    order_id: str
    amount_paise: int           # for Razorpay (100x INR amount)
    amount_cents: int           # for Stripe (100x USD amount)
    currency: str
    provider: str               # razorpay | stripe
    topup_code: str
    energy_points: int


@dataclass
class TopupCreditResult:
    success: bool
    user_id: str
    energy_credited: int
    new_balance: Decimal
    provider_payment_id: str
    invoice_number: Optional[str] = None
    error: Optional[str] = None


class TopupService:
    """
    Manages prepaid energy top-up flows.
    Idempotency enforced at financial_ledger level.
    """

    async def initiate_topup(
        self,
        db: AsyncSession,
        user_id: str,
        topup_code: str,
        country_code: str = "IN",
        customer_gstin: Optional[str] = None,
    ) -> TopupInitiateResult:
        """
        Create payment order for a top-up.
        Returns gateway order details for frontend checkout.
        """
        plan = TOPUP_CATALOG.get(topup_code)
        if not plan:
            raise ValueError(f"Unknown top-up code: {topup_code}")

        from services.pricing.regional_pricing import get_pricing_engine
        pricing = get_pricing_engine()
        price_result = pricing.compute_pricing(
            topup_code, country_code=country_code, customer_gstin=customer_gstin
        )

        if price_result.gateway == "razorpay":
            order_id = await self._create_razorpay_order(
                user_id=user_id,
                amount_inr=price_result.gross_amount,
                topup_code=topup_code,
            )
            amount_paise = int(price_result.gross_amount * 100)
            return TopupInitiateResult(
                order_id=order_id,
                amount_paise=amount_paise,
                amount_cents=0,
                currency="INR",
                provider="razorpay",
                topup_code=topup_code,
                energy_points=plan["energy_points"],
            )
        else:
            order_id = await self._create_stripe_intent(
                user_id=user_id,
                amount_usd=price_result.gross_amount,
                topup_code=topup_code,
            )
            return TopupInitiateResult(
                order_id=order_id,
                amount_paise=0,
                amount_cents=int(price_result.gross_amount * 100),
                currency="USD",
                provider="stripe",
                topup_code=topup_code,
                energy_points=plan["energy_points"],
            )

    async def credit_topup(
        self,
        db: AsyncSession,
        user_id: str,
        topup_code: str,
        provider: str,
        provider_payment_id: str,
        gross_amount: Decimal,
        currency: str,
        org_id: Optional[int] = None,
    ) -> TopupCreditResult:
        """
        Credit energy wallet after payment confirmation.
        IDEMPOTENT: safe to call multiple times with same provider_payment_id.
        Called from webhook handler.
        """
        plan = TOPUP_CATALOG.get(topup_code)
        if not plan:
            return TopupCreditResult(
                success=False, user_id=user_id, energy_credited=0,
                new_balance=Decimal("0"), provider_payment_id=provider_payment_id,
                error=f"Unknown topup: {topup_code}",
            )

        energy_points = plan["energy_points"]

        # Check if already credited (idempotency)
        from database.models import FinancialLedger
        from sqlalchemy import select

        existing = await db.execute(
            select(FinancialLedger).where(
                FinancialLedger.provider == provider,
                FinancialLedger.provider_payment_id == provider_payment_id,
            )
        )
        if existing.scalar_one_or_none():
            logger.info(
                "TopupService: duplicate topup credit ignored: provider=%s payment_id=%s",
                provider, provider_payment_id[:12],
            )
            # Return current balance
            from services.wallet_service import get_wallet_service
            wallet = await get_wallet_service().get_cached_balance(db, user_id)
            return TopupCreditResult(
                success=True,  # Idempotent success
                user_id=user_id,
                energy_credited=0,
                new_balance=wallet.available_balance,
                provider_payment_id=provider_payment_id,
            )

        # Write financial ledger (idempotency via UNIQUE constraint)
        from services.invoice_service import get_invoice_service
        invoice_number = await get_invoice_service().generate_invoice_number(db)

        ledger_entry = FinancialLedger(
            user_id=user_id,
            org_id=org_id,
            transaction_type="purchase",
            currency=currency,
            gross_amount=gross_amount,
            gateway_fee=Decimal("0"),
            net_amount=gross_amount,
            tax_rate=Decimal("0"),
            tax_amount=Decimal("0"),
            tax_type="TOPUP",
            provider=provider,
            provider_payment_id=provider_payment_id,
            invoice_number=invoice_number,
            created_by=f"webhook:{provider}",
        )
        db.add(ledger_entry)

        # Credit energy wallet
        from services.energy_ledger import get_energy_ledger
        from services.wallet_service import get_wallet_service

        energy_svc = get_energy_ledger()
        await energy_svc.credit(
            db=db,
            user_id=user_id,
            delta_points=Decimal(str(energy_points)),
            reason=f"topup:{topup_code}:{provider_payment_id[:12]}",
            org_id=org_id,
        )

        wallet_svc = get_wallet_service()
        wallet = await wallet_svc.credit_cache(
            db=db,
            user_id=user_id,
            amount=Decimal(str(energy_points)),
            org_id=org_id,
        )

        await db.flush()

        # Emit billing.updated event
        try:
            from services.websocket.billing_ws_broadcaster import get_ws_broadcaster
            await get_ws_broadcaster().send_billing_updated(
                user_id=user_id,
                update_kind="topup_credited",
                plan_code=topup_code,
                energy_credited=energy_points,
                payment_amount_inr=gross_amount if currency == "INR" else None,
                invoice_number=invoice_number,
            )
            # Also emit wallet.updated
            await get_ws_broadcaster().send_wallet_updated(
                user_id=user_id,
                wallet_version=0,   # wallet.version is auto-incremented
                cached_balance=wallet.cached_balance,
                reserved_balance=wallet.reserved_balance,
                available_balance=wallet.available_balance,
                delta=Decimal(str(energy_points)),
                reason=f"topup:{topup_code}",
                org_id=org_id,
            )
        except Exception as exc:
            logger.warning("TopupService: WS emit failed: %s", exc)

        logger.info(
            "TopupService: credited user=%s energy=%d provider=%s payment=%s invoice=%s",
            user_id, energy_points, provider, provider_payment_id[:12], invoice_number,
        )

        return TopupCreditResult(
            success=True,
            user_id=user_id,
            energy_credited=energy_points,
            new_balance=wallet.available_balance,
            provider_payment_id=provider_payment_id,
            invoice_number=invoice_number,
        )

    async def _create_razorpay_order(
        self, user_id: str, amount_inr: Decimal, topup_code: str
    ) -> str:
        """Create Razorpay order. Returns order_id."""
        import os
        key_id = os.getenv("RAZORPAY_KEY_ID", "")
        key_secret = os.getenv("RAZORPAY_KEY_SECRET", "")
        if not key_id or not key_secret:
            # Dev fallback
            return f"order_DEV_{topup_code}_{int(amount_inr * 100)}"
        try:
            import razorpay
            client = razorpay.Client(auth=(key_id, key_secret))
            order = client.order.create({
                "amount": int(amount_inr * 100),
                "currency": "INR",
                "notes": {"user_id": user_id, "topup_code": topup_code},
            })
            return order["id"]
        except Exception as exc:
            logger.error("Razorpay order creation failed: %s", exc)
            raise

    async def _create_stripe_intent(
        self, user_id: str, amount_usd: Decimal, topup_code: str
    ) -> str:
        """Create Stripe PaymentIntent. Returns client_secret."""
        import os
        stripe_key = os.getenv("STRIPE_SECRET_KEY", "")
        if not stripe_key:
            return f"pi_DEV_{topup_code}_{int(amount_usd * 100)}"
        try:
            import stripe
            stripe.api_key = stripe_key
            intent = stripe.PaymentIntent.create(
                amount=int(amount_usd * 100),
                currency="usd",
                metadata={"user_id": user_id, "topup_code": topup_code},
            )
            return intent["client_secret"]
        except Exception as exc:
            logger.error("Stripe intent creation failed: %s", exc)
            raise


_service: Optional[TopupService] = None


def get_topup_service() -> TopupService:
    global _service
    if _service is None:
        _service = TopupService()
    return _service
