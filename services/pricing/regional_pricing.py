"""
Regional Pricing Engine - INR/USD with Razorpay/Stripe split.

Canonical subscription ladder (June 2026):
  - Free:     ₹0/mo   | $0/mo    | BYOK-only, 50 req/mo cap
  - Starter:  ₹99/mo  | $1.19/mo | 500 msgs, Groq 8B + Gemini Flash routing
  - Pro:      ₹599/mo | $7.22/mo | 1,500 msgs, Groq 70B + Haiku + Flash routing
  - Team:     ₹1,999/mo | $24.08/mo | 6,000 msgs, Haiku primary, 5 seats
  - Business: ₹4,999/mo | $60.23/mo | 15,000 msgs, Haiku 40%, 15 seats [NEW]
  - Enterprise: ₹9,999/mo | $120.47/mo | 25,000 msgs, Sonnet 4 primary, unlimited seats

Payment gateways:
  - India (IN): Razorpay with GST (18%)
  - EU: Stripe with local VAT
  - International: Stripe, no tax
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from services.plan_config import normalize_plan

logger = logging.getLogger(__name__)


PLAN_REGISTRY: dict[str, dict] = {
    "free": {
        "name": "Free",
        "price_usd": Decimal("0.00"),
        "price_inr": Decimal("0.00"),
        "energy_points": 0,
        "modes": ["fast"],
        "max_concurrent": 2,
        "rate_limit_rpm": 10,
        "context_window_k": 2,
        "is_subscription": True,
        "is_topup": False,
        "target_margin_pct": 100.0,
        "byok_only": True,
    },
    "starter": {
        "name": "Starter",
        "price_usd": Decimal("1.19"),
        "price_inr": Decimal("99.00"),
        "energy_points": 500,
        "modes": ["fast"],
        "max_concurrent": 2,
        "rate_limit_rpm": 20,
        "context_window_k": 8,
        "is_subscription": True,
        "is_topup": False,
        "target_margin_pct": 96.6,
    },
    "pro": {
        "name": "Pro",
        "price_usd": Decimal("7.22"),
        "price_inr": Decimal("599.00"),
        "energy_points": 1500,
        "modes": ["fast", "balanced", "coding", "long_context"],
        "max_concurrent": 5,
        "rate_limit_rpm": 60,
        "context_window_k": 32,
        "is_subscription": True,
        "is_topup": False,
        "target_margin_pct": 89.0,
    },
    "team": {
        "name": "Team",
        "price_usd": Decimal("24.08"),
        "price_inr": Decimal("1999.00"),
        "energy_points": 6000,
        "modes": ["fast", "balanced", "deep", "coding", "long_context", "enterprise_safe"],
        "max_concurrent": 10,
        "rate_limit_rpm": 120,
        "context_window_k": 64,
        "is_subscription": True,
        "is_topup": False,
        "target_margin_pct": 87.3,
    },
    "business": {
        "name": "Business",
        "price_usd": Decimal("60.23"),
        "price_inr": Decimal("4999.00"),
        "energy_points": 15000,
        "modes": ["fast", "balanced", "deep", "coding", "long_context", "enterprise_safe"],
        "max_concurrent": 15,
        "rate_limit_rpm": 300,
        "context_window_k": 128,
        "is_subscription": True,
        "is_topup": False,
        "target_margin_pct": 88.3,
    },
    "enterprise": {
        "name": "Enterprise",
        "price_usd": Decimal("120.47"),
        "price_inr": Decimal("9999.00"),
        "energy_points": 25000,
        "modes": ["fast", "balanced", "deep", "coding", "long_context", "enterprise_safe"],
        "max_concurrent": 30,
        "rate_limit_rpm": 1000,
        "context_window_k": 200,
        "is_subscription": True,
        "is_topup": False,
        "target_margin_pct": 58.3,  # Accurate: Claude Sonnet 4 + GPT-5 at 20% are expensive
    },
    "topup_standard": {
        "name": "Top-up (2,000 credits)",
        "price_usd": Decimal("6.02"),
        "price_inr": Decimal("499.00"),
        "energy_points": 2000,
        "modes": None,
        "max_concurrent": None,
        "rate_limit_rpm": None,
        "context_window_k": None,
        "is_subscription": False,
        "is_topup": True,
        "target_margin_pct": 50.0,
    },
}

INDIA_GST_RATE = Decimal("0.18")
EU_VAT_RATES: dict[str, Decimal] = {
    "DE": Decimal("0.19"),
    "FR": Decimal("0.20"),
    "GB": Decimal("0.20"),
    "NL": Decimal("0.21"),
    "IT": Decimal("0.22"),
    "ES": Decimal("0.21"),
    "SE": Decimal("0.25"),
    "DK": Decimal("0.25"),
    "PL": Decimal("0.23"),
}


@dataclass
class PricingResult:
    plan_code: str
    currency: str
    gross_amount: Decimal
    net_amount: Decimal
    tax_amount: Decimal
    tax_rate: Decimal
    tax_type: str
    hsn_sac_code: str = "998314"
    gateway: str = "razorpay"
    energy_points: int = 0
    is_topup: bool = False


@dataclass
class UpgradeProration:
    old_plan: str
    new_plan: str
    days_remaining: int
    proration_credit_inr: Decimal
    charge_amount_inr: Decimal
    currency: str


def _catalog_code(plan_code: str) -> str:
    if plan_code == "topup_standard":
        return plan_code
    return normalize_plan(plan_code)


class RegionalPricingEngine:
    """Computes display prices, taxes, and gateway routing for supported regions."""

    def get_plan(self, plan_code: str) -> Optional[dict]:
        return PLAN_REGISTRY.get(_catalog_code(plan_code))

    def get_all_active_plans(self) -> list[dict]:
        return [
            {"code": code, **plan}
            for code, plan in PLAN_REGISTRY.items()
            if plan["is_subscription"]
        ]

    def compute_pricing(
        self,
        plan_code: str,
        country_code: str = "IN",
        customer_gstin: Optional[str] = None,
        billing_state: Optional[str] = None,
        company_state: str = "MH",
    ) -> PricingResult:
        code = _catalog_code(plan_code)
        plan = PLAN_REGISTRY.get(code)
        if not plan:
            raise ValueError(f"Unknown plan: {plan_code}")

        if country_code == "IN":
            return self._india_pricing(code, plan, customer_gstin, billing_state, company_state)
        if country_code in EU_VAT_RATES:
            return self._eu_pricing(code, plan, country_code, customer_gstin)
        return self._international_pricing(code, plan)

    def _india_pricing(
        self,
        plan_code: str,
        plan: dict,
        gstin: Optional[str],
        billing_state: Optional[str],
        company_state: str,
    ) -> PricingResult:
        gross = plan["price_inr"]
        is_b2b = bool(gstin and len(gstin) >= 15)

        if is_b2b:
            net = gross
            tax = (net * INDIA_GST_RATE).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            total = net + tax
            inter_state = billing_state and billing_state.upper() != company_state.upper()
            tax_type = "IGST" if inter_state else "GST"
        else:
            net = (gross / (1 + INDIA_GST_RATE)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            tax = gross - net
            total = gross
            tax_type = "GST"

        return PricingResult(
            plan_code=plan_code,
            currency="INR",
            gross_amount=total,
            net_amount=net,
            tax_amount=tax,
            tax_rate=INDIA_GST_RATE,
            tax_type=tax_type,
            gateway="razorpay",
            energy_points=plan["energy_points"],
            is_topup=plan["is_topup"],
        )

    def _eu_pricing(
        self,
        plan_code: str,
        plan: dict,
        country_code: str,
        vat_number: Optional[str],
    ) -> PricingResult:
        gross_usd = plan["price_usd"]
        vat_rate = EU_VAT_RATES.get(country_code, Decimal("0.20"))
        is_b2b = bool(vat_number)

        if is_b2b:
            net = gross_usd
            tax = Decimal("0")
            tax_type = "VAT_RC"
        else:
            net = gross_usd
            tax = (net * vat_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            tax_type = "VAT"

        return PricingResult(
            plan_code=plan_code,
            currency="USD",
            gross_amount=net + tax,
            net_amount=net,
            tax_amount=tax,
            tax_rate=vat_rate,
            tax_type=tax_type,
            gateway="stripe",
            energy_points=plan["energy_points"],
            is_topup=plan["is_topup"],
        )

    def _international_pricing(self, plan_code: str, plan: dict) -> PricingResult:
        gross_usd = plan["price_usd"]
        return PricingResult(
            plan_code=plan_code,
            currency="USD",
            gross_amount=gross_usd,
            net_amount=gross_usd,
            tax_amount=Decimal("0"),
            tax_rate=Decimal("0"),
            tax_type="EXEMPT",
            gateway="stripe",
            energy_points=plan["energy_points"],
            is_topup=plan["is_topup"],
        )

    @staticmethod
    def _custom_enterprise_result(plan_code: str, plan: dict, currency: str) -> PricingResult:
        return PricingResult(
            plan_code=plan_code,
            currency=currency,
            gross_amount=Decimal("0"),
            net_amount=Decimal("0"),
            tax_amount=Decimal("0"),
            tax_rate=Decimal("0"),
            tax_type="CUSTOM",
            gateway="manual",
            energy_points=plan["energy_points"],
            is_topup=plan["is_topup"],
        )

    def compute_upgrade_proration(
        self,
        old_plan_code: str,
        new_plan_code: str,
        days_in_period: int,
        days_elapsed: int,
        country_code: str = "IN",
    ) -> UpgradeProration:
        old_code = _catalog_code(old_plan_code)
        new_code = _catalog_code(new_plan_code)
        old_plan = PLAN_REGISTRY[old_code]
        new_plan = PLAN_REGISTRY[new_code]

        days_remaining = max(0, days_in_period - days_elapsed)
        currency = "INR" if country_code == "IN" else "USD"
        old_price = old_plan["price_inr"] if currency == "INR" else old_plan["price_usd"]
        new_price = new_plan["price_inr"] if currency == "INR" else new_plan["price_usd"]

        daily_rate = old_price / Decimal(str(days_in_period))
        credit = (daily_rate * Decimal(str(days_remaining))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        charge = max(Decimal("0"), new_price - credit)

        return UpgradeProration(
            old_plan=old_code,
            new_plan=new_code,
            days_remaining=days_remaining,
            proration_credit_inr=credit,
            charge_amount_inr=charge,
            currency=currency,
        )

    def is_upgrade(self, from_plan: str, to_plan: str) -> bool:
        order = {"free": 0, "starter": 1, "pro": 2, "team": 3, "business": 4, "enterprise": 5}
        return order.get(_catalog_code(to_plan), 0) > order.get(_catalog_code(from_plan), 0)

    def mode_allowed(self, plan_code: str, mode: str) -> bool:
        plan = PLAN_REGISTRY.get(_catalog_code(plan_code))
        if not plan:
            return False
        allowed = plan.get("modes")
        if allowed is None:
            return True
        return mode in allowed


_engine: Optional[RegionalPricingEngine] = None


def get_pricing_engine() -> RegionalPricingEngine:
    global _engine
    if _engine is None:
        _engine = RegionalPricingEngine()
    return _engine
