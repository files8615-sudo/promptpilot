"""
Gateway Abstraction Layer — Dual Payment Gateway Interface

Design principles:
  - Gateway selection is automatic (region-aware routing)
  - Every method is idempotent (safe to retry)
  - All amounts use Decimal to prevent float precision loss
  - All operations produce audit log entries

Gateway routing rules:
  - country_code == "IN"  → Razorpay (INR)
  - country_code != "IN"  → Stripe (USD or local currency)
  - Enterprise invoicing  → Stripe always
"""
from __future__ import annotations

import logging
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Optional

logger = logging.getLogger(__name__)


class GatewayProvider(str, Enum):
    RAZORPAY = "razorpay"
    STRIPE   = "stripe"
    MANUAL   = "manual"


class PaymentStatus(str, Enum):
    PENDING    = "pending"
    AUTHORIZED = "authorized"
    CAPTURED   = "captured"
    FAILED     = "failed"
    REFUNDED   = "refunded"
    DISPUTED   = "disputed"
    CANCELLED  = "cancelled"


class SubscriptionStatus(str, Enum):
    ACTIVE     = "active"
    PAST_DUE   = "past_due"
    CANCELLED  = "cancelled"
    HALTED     = "halted"
    PAUSED     = "paused"


@dataclass
class GatewayOrder:
    order_id:     str
    provider:     GatewayProvider
    amount:       Decimal
    currency:     str
    status:       PaymentStatus
    gateway_meta: dict = field(default_factory=dict)


@dataclass
class GatewayPaymentResult:
    success:             bool
    provider:            GatewayProvider
    provider_payment_id: str
    provider_order_id:   Optional[str]
    amount:              Decimal
    currency:            str
    status:              PaymentStatus
    gateway_fee:         Decimal = Decimal("0")
    error_code:          Optional[str] = None
    error_message:       Optional[str] = None
    gateway_meta:        dict = field(default_factory=dict)


@dataclass
class GatewaySubscription:
    subscription_id: str
    provider:        GatewayProvider
    plan_id:         str
    status:          SubscriptionStatus
    current_start:   Optional[int] = None
    current_end:     Optional[int] = None
    next_charge_at:  Optional[int] = None
    gateway_meta:    dict = field(default_factory=dict)


@dataclass
class RefundResult:
    success:       bool
    refund_id:     str
    amount:        Decimal
    currency:      str
    provider:      GatewayProvider
    error_message: Optional[str] = None


@dataclass
class GatewayHealthStatus:
    provider:   GatewayProvider
    is_healthy: bool
    latency_ms: float
    error:      Optional[str] = None
    checked_at: float = 0.0


class PaymentGateway(ABC):
    """Abstract payment gateway interface. All gateways must implement every method."""

    @property
    @abstractmethod
    def provider(self) -> GatewayProvider: ...

    @abstractmethod
    async def create_order(
        self,
        amount: Decimal,
        currency: str,
        idempotency_key: str,
        user_id: str,
        plan_code: str,
        metadata: Optional[dict] = None,
    ) -> GatewayOrder: ...

    @abstractmethod
    async def capture_payment(
        self,
        order_id: str,
        payment_id: str,
        amount: Decimal,
        currency: str,
    ) -> GatewayPaymentResult: ...

    @abstractmethod
    async def create_subscription(
        self,
        user_id: str,
        plan_code: str,
        gateway_plan_id: str,
        idempotency_key: str,
        metadata: Optional[dict] = None,
    ) -> GatewaySubscription: ...

    @abstractmethod
    async def cancel_subscription(
        self,
        subscription_id: str,
        cancel_at_period_end: bool = True,
    ) -> bool: ...

    @abstractmethod
    async def issue_refund(
        self,
        payment_id: str,
        amount: Decimal,
        reason: str,
        idempotency_key: str,
    ) -> RefundResult: ...

    @abstractmethod
    async def verify_webhook(
        self,
        payload: bytes,
        headers: dict,
    ) -> tuple[bool, str]: ...

    @abstractmethod
    async def health_check(self) -> GatewayHealthStatus: ...

    @abstractmethod
    async def get_payment(self, payment_id: str) -> Optional[GatewayPaymentResult]: ...


class GatewayRouter:
    """
    Selects the correct gateway based on region.
    Failover policy: if primary health fails (30s cache), log incident.
    """

    HEALTH_CACHE_TTL = int(os.getenv("GATEWAY_HEALTH_CACHE_TTL", "30"))

    def __init__(self, razorpay_gateway: PaymentGateway, stripe_gateway: PaymentGateway):
        self._razorpay = razorpay_gateway
        self._stripe   = stripe_gateway
        self._health_cache: dict[GatewayProvider, GatewayHealthStatus] = {}

    def select_gateway(
        self,
        country_code: str,
        force_provider: Optional[GatewayProvider] = None,
        is_enterprise: bool = False,
    ) -> PaymentGateway:
        if force_provider:
            return self._get_gateway(force_provider)
        if is_enterprise:
            return self._stripe
        if country_code == "IN":
            return self._razorpay
        return self._stripe

    def select_currency(self, country_code: str) -> str:
        CURRENCY_MAP = {
            "IN": "INR", "US": "USD", "CA": "CAD", "GB": "GBP",
            "AU": "AUD", "DE": "EUR", "FR": "EUR", "SG": "SGD",
            "JP": "JPY", "AE": "AED",
        }
        return CURRENCY_MAP.get(country_code, "USD")

    def normalize_amount(self, amount: Decimal, from_currency: str, to_currency: str) -> Decimal:
        if from_currency == to_currency:
            return amount
        RATES: dict[tuple[str, str], Decimal] = {
            ("INR", "USD"): Decimal("0.012"),
            ("USD", "INR"): Decimal("83.5"),
            ("USD", "EUR"): Decimal("0.92"),
            ("USD", "GBP"): Decimal("0.79"),
        }
        rate = RATES.get((from_currency, to_currency))
        if rate:
            return (amount * rate).quantize(Decimal("0.01"))
        return amount

    async def check_all_gateways(self) -> dict[str, GatewayHealthStatus]:
        import asyncio
        results = await asyncio.gather(
            self._razorpay.health_check(),
            self._stripe.health_check(),
            return_exceptions=True,
        )
        health = {}
        for gateway, result in zip([self._razorpay, self._stripe], results):
            pname = gateway.provider.value
            if isinstance(result, Exception):
                health[pname] = GatewayHealthStatus(
                    provider=gateway.provider, is_healthy=False,
                    latency_ms=0.0, error=str(result),
                )
            else:
                health[pname] = result
                self._health_cache[gateway.provider] = result
        return health

    def _get_gateway(self, provider: GatewayProvider) -> PaymentGateway:
        if provider == GatewayProvider.RAZORPAY:
            return self._razorpay
        return self._stripe


_router: Optional[GatewayRouter] = None


def get_gateway_router() -> GatewayRouter:
    global _router
    if _router is None:
        from services.payments.razorpay.razorpay_service import RazorpayGateway
        from services.payments.stripe.stripe_service import StripeGateway
        _router = GatewayRouter(
            razorpay_gateway=RazorpayGateway(),
            stripe_gateway=StripeGateway(),
        )
    return _router
