from services.plan_config import (
    FREE,
    PRO,
    TEAM,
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
    assert [plan["code"] for plan in catalog] == [FREE, PRO, TEAM]

    assert get_plan_pricing(FREE).price_usd == 0.0
    assert get_plan_pricing(PRO).price_usd == 10.0
    assert get_plan_pricing(TEAM).price_usd == 25.0

    assert catalog[1]["display_price"] == "$10/mo"
    assert catalog[1]["display_price_inr"] == "INR 830/mo"


def test_legacy_plan_codes_map_to_team():
    assert normalize_plan("pro_plus") == TEAM
    assert normalize_plan("business") == TEAM
    assert normalize_plan("enterprise") == TEAM
    assert plan_from_db_code("pro_plus") == TEAM


def test_free_profit_safe_limits():
    free_features = get_features(FREE)
    free_limits = get_plan_limits(FREE)
    assert free_features.byok is True
    assert free_features.managed_api_keys is False
    assert free_limits.monthly_credits == 0

    limits = get_plan_limits(PRO)
    assert limits.monthly_credits > 0
    assert limits.managed_cost_ceiling_usd <= 3.50
    assert limits.team_seat_limit == 1
    assert limits.premium_route_access == "managed_with_limits"

    constraints = get_model_constraints(FREE)
    assert constraints.allowed_tiers == ("cheap",)
    assert constraints.high_tier_probability == 0.0


def test_upgrade_path():
    assert get_next_plan_code(FREE) == PRO
    assert get_next_plan_code(PRO) == TEAM
    assert get_next_plan_code(TEAM) is None

