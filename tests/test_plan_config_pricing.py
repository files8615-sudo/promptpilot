from services.plan_config import (
    FREE,
    STARTER,
    PRO,
    TEAM,
    BUSINESS,
    ENTERPRISE,
    get_features,
    get_model_constraints,
    get_next_plan_code,
    get_plan_catalog,
    get_plan_limits,
    get_plan_pricing,
    normalize_plan,
    plan_from_db_code,
)


def test_revised_plan_ladder_and_prices():
    catalog = get_plan_catalog()
    assert [plan["code"] for plan in catalog] == [FREE, STARTER, PRO, TEAM, BUSINESS, ENTERPRISE]

    assert get_plan_pricing(FREE).price_usd == 0.0
    assert get_plan_pricing(STARTER).price_usd == 1.19
    assert get_plan_pricing(PRO).price_usd == 7.22
    assert get_plan_pricing(TEAM).price_usd == 24.08
    assert get_plan_pricing(BUSINESS).price_usd == 60.23
    assert get_plan_pricing(ENTERPRISE).price_usd == 120.47

    # Check display price strings
    assert catalog[1]["display_price_usd"] == "$1.19/mo"
    assert catalog[1]["display_price_inr"] == "₹99/mo"

    assert catalog[2]["display_price_usd"] == "$7.22/mo"
    assert catalog[2]["display_price_inr"] == "₹599/mo"


def test_legacy_plan_codes_map_to_team():
    assert normalize_plan("pro_plus") == TEAM
    assert normalize_plan("business") == BUSINESS
    assert normalize_plan("enterprise") == ENTERPRISE
    assert plan_from_db_code("pro_plus") == TEAM


def test_free_profit_safe_limits():
    free_features = get_features(FREE)
    free_limits = get_plan_limits(FREE)
    assert free_features.byok is True
    assert free_features.managed_api_keys is False
    assert free_limits.monthly_credits == 0

    limits = get_plan_limits(PRO)
    assert limits.monthly_credits > 0
    assert limits.managed_cost_ceiling_usd <= 6.50
    assert limits.team_seat_limit == 1
    assert limits.premium_route_access == "managed_with_limits"

    constraints = get_model_constraints(FREE)
    assert constraints.allowed_tiers == ("cheap",)
    assert constraints.high_tier_probability == 0.0


def test_upgrade_path():
    assert get_next_plan_code(FREE) == STARTER
    assert get_next_plan_code(STARTER) == PRO
    assert get_next_plan_code(PRO) == TEAM
    assert get_next_plan_code(TEAM) == BUSINESS
    assert get_next_plan_code(BUSINESS) == ENTERPRISE
    assert get_next_plan_code(ENTERPRISE) is None
