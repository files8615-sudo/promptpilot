"""
Tests - Regional Pricing Engine

Covers the developer-first Free, Starter, Pro, and Team plan ladder.
"""
from decimal import Decimal

import pytest

from services.pricing.regional_pricing import PLAN_REGISTRY, RegionalPricingEngine


@pytest.fixture
def engine():
    return RegionalPricingEngine()


class TestIndiaPricing:
    def test_free_india_b2c(self, engine):
        result = engine.compute_pricing("free", country_code="IN")
        assert result.currency == "INR"
        assert result.gateway == "razorpay"
        assert result.gross_amount == Decimal("0.00")
        assert result.energy_points == 0

    def test_starter_india_b2c(self, engine):
        result = engine.compute_pricing("starter", country_code="IN")
        assert result.currency == "INR"
        assert result.gateway == "razorpay"
        assert result.tax_type == "GST"
        assert result.gross_amount == Decimal("249.00")
        assert result.energy_points == 600
        expected_net = (Decimal("249") / Decimal("1.18")).quantize(Decimal("0.01"))
        assert result.net_amount == expected_net

    def test_pro_india_b2c(self, engine):
        result = engine.compute_pricing("pro", country_code="IN")
        assert result.gross_amount == Decimal("830.00")
        assert result.energy_points == 3000

    def test_team_india_b2c(self, engine):
        result = engine.compute_pricing("team", country_code="IN")
        assert result.gross_amount == Decimal("2075.00")
        assert result.energy_points == 9000

    def test_legacy_pro_plus_aliases_to_team(self, engine):
        result = engine.compute_pricing("pro_plus", country_code="IN")
        assert result.plan_code == "team"
        assert result.gross_amount == Decimal("2075.00")

    def test_india_b2b_gstin(self, engine):
        result = engine.compute_pricing(
            "pro",
            country_code="IN",
            customer_gstin="27AAACR5055K1ZA",
            billing_state="MH",
        )
        assert result.tax_type == "GST"
        assert result.gross_amount > Decimal("830.00")
        assert result.tax_amount > Decimal("0")

    def test_india_b2b_igst_inter_state(self, engine):
        result = engine.compute_pricing(
            "pro",
            country_code="IN",
            customer_gstin="29AAACR5055K1ZA",
            billing_state="KA",
            company_state="MH",
        )
        assert result.tax_type == "IGST"

    def test_topup_india(self, engine):
        result = engine.compute_pricing("topup_standard", country_code="IN")
        assert result.energy_points == 2000
        assert result.is_topup is True
        assert result.gross_amount == Decimal("415.00")


class TestInternationalPricing:
    def test_us_starter(self, engine):
        result = engine.compute_pricing("starter", country_code="US")
        assert result.currency == "USD"
        assert result.gateway == "stripe"
        assert result.tax_type == "EXEMPT"
        assert result.tax_amount == Decimal("0")
        assert result.gross_amount == Decimal("3.00")

    def test_eu_germany_vat(self, engine):
        result = engine.compute_pricing("pro", country_code="DE")
        assert result.currency == "USD"
        assert result.tax_type == "VAT"
        assert result.tax_rate == Decimal("0.19")
        assert result.gross_amount > Decimal("10.00")

    def test_eu_b2b_reverse_charge(self, engine):
        result = engine.compute_pricing("pro", country_code="DE", customer_gstin="DE123456789")
        assert result.tax_type == "VAT_RC"
        assert result.tax_amount == Decimal("0")
        assert result.gross_amount == Decimal("10.00")


class TestUpgradeProration:
    def test_starter_to_pro_proration(self, engine):
        result = engine.compute_upgrade_proration(
            old_plan_code="starter",
            new_plan_code="pro",
            days_in_period=30,
            days_elapsed=10,
        )
        expected_credit = (Decimal("249") / Decimal("30") * Decimal("20")).quantize(Decimal("0.01"))
        assert result.days_remaining == 20
        assert result.proration_credit_inr == expected_credit
        assert result.charge_amount_inr == max(Decimal("0"), Decimal("830") - expected_credit)

    def test_full_period_upgrade(self, engine):
        result = engine.compute_upgrade_proration(
            old_plan_code="starter",
            new_plan_code="pro",
            days_in_period=30,
            days_elapsed=0,
        )
        assert result.proration_credit_inr == Decimal("249.00")
        assert result.charge_amount_inr == Decimal("581.00")


class TestPlanConstraints:
    def test_all_plans_have_required_fields(self, engine):
        required = [
            "price_inr",
            "price_usd",
            "energy_points",
            "modes",
            "max_concurrent",
            "rate_limit_rpm",
            "context_window_k",
            "target_margin_pct",
        ]
        for code, plan in PLAN_REGISTRY.items():
            for field in required:
                assert field in plan, f"Plan {code} missing field: {field}"

    def test_mode_enforcement(self, engine):
        assert engine.mode_allowed("free", "fast") is True
        assert engine.mode_allowed("free", "balanced") is False
        assert engine.mode_allowed("starter", "balanced") is True
        assert engine.mode_allowed("starter", "deep") is False
        assert engine.mode_allowed("pro", "long_context") is True
        assert engine.mode_allowed("pro", "deep") is False
        assert engine.mode_allowed("team", "deep") is True

    def test_upgrade_detection(self, engine):
        assert engine.is_upgrade("free", "starter") is True
        assert engine.is_upgrade("starter", "pro") is True
        assert engine.is_upgrade("pro", "team") is True
        assert engine.is_upgrade("team", "pro") is False
        assert engine.is_upgrade("pro_plus", "team") is False

    def test_energy_points_increase_with_plan(self):
        assert PLAN_REGISTRY["free"]["energy_points"] == 0
        assert PLAN_REGISTRY["starter"]["energy_points"] < PLAN_REGISTRY["pro"]["energy_points"]
        assert PLAN_REGISTRY["pro"]["energy_points"] < PLAN_REGISTRY["team"]["energy_points"]

    def test_free_tier_is_byok_only(self):
        assert PLAN_REGISTRY["free"]["price_usd"] == Decimal("0.00")
        assert PLAN_REGISTRY["free"]["byok_only"] is True
