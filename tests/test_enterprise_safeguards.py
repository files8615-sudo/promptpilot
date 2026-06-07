"""
Unit and simulation tests for Enterprise tier integration, Monthly Margin Guard,
Provider-Specific Budgets, Confidence-Based Escalation, and Premium Concurrency slots.
"""
from __future__ import annotations

import pytest
from decimal import Decimal
from services.plan_config import get_plan_limits, get_features, get_public_plan
from services.routing.tier_execution_caps import get_tier_execution_caps, TierExecutionCaps
from services.routing.engine import get_routing_engine, RoutingRequest
from services.routing.premium_concurrency_limiter import PremiumConcurrencyLimiter
from fastapi import HTTPException

class TestEnterpriseSafeguards:
    def test_enterprise_plan_config(self):
        limits = get_plan_limits("enterprise")
        features = get_features("enterprise")
        pub = get_public_plan("enterprise")
        
        assert limits.premium_route_access == "dedicated"
        assert limits.max_context_tokens == 128000
        assert features.dedicated_routing is True
        assert features.slo_enforcement is True
        assert pub["display_price"] == "Custom"
        assert "Dedicated routing pool" in pub["features"]

    def test_team_and_enterprise_caps(self):
        caps = TierExecutionCaps(window_size=10)
        # Free is 0%
        assert caps.is_premium_allowed_sync("user_f", "free") is False
        
        # Team cap is 20%
        for _ in range(8):
            caps.record_routing_decision("user_t", "team", is_premium=False)
        assert caps.is_premium_allowed_sync("user_t", "team") is True
        
        caps.record_routing_decision("user_t", "team", is_premium=True)
        caps.record_routing_decision("user_t", "team", is_premium=True)
        # Now 2/10 = 20%, which is exactly the cap. If we add another premium, it should exceed it.
        caps.record_routing_decision("user_t", "team", is_premium=True)
        assert caps.is_premium_allowed_sync("user_t", "team") is False

        # Enterprise cap is 50%
        for _ in range(5):
            caps.record_routing_decision("user_e", "enterprise", is_premium=False)
        for _ in range(4):
            caps.record_routing_decision("user_e", "enterprise", is_premium=True)
        assert caps.is_premium_allowed_sync("user_e", "enterprise") is True
        
        caps.record_routing_decision("user_e", "enterprise", is_premium=True)
        caps.record_routing_decision("user_e", "enterprise", is_premium=True)
        assert caps.is_premium_allowed_sync("user_e", "enterprise") is False

    def test_monthly_margin_guard(self):
        engine = get_routing_engine()
        # High complexity prompt
        prompt = "Write a long comprehensive report and detailed guide. We need to prove, verify, and solve this algorithm.\n```python\ndef fib(n):\n    class Node:\n        const x = 1\n        import math\n```"
        
        # High margin case -> should remain high
        req_ok = RoutingRequest(
            request_id="test_margin_ok",
            user_id="user_margin_guard",
            org_id="org_test",
            plan_code="team",
            raw_input=prompt,
            monthly_revenue_usd=100.0,
            monthly_spend_usd=10.0, # 90% margin
            wallet_balance=Decimal("100"),
        )
        dec_ok = engine.decide(req_ok)
        assert dec_ok.tier == "high"

        # Low margin case (< 25%) -> should downgrade to mid
        req_bad = RoutingRequest(
            request_id="test_margin_bad",
            user_id="user_margin_guard",
            org_id="org_test",
            plan_code="team",
            raw_input=prompt,
            monthly_revenue_usd=100.0,
            monthly_spend_usd=80.0, # 20% margin
            wallet_balance=Decimal("100"),
        )
        dec_bad = engine.decide(req_bad)
        assert dec_bad.tier == "mid"
        assert "MONTHLY_MARGIN_GUARD" in dec_bad.routing_reason

    def test_provider_specific_escalation_budgets(self):
        engine = get_routing_engine()
        prompt = "Write a long comprehensive report and detailed guide. We need to prove, verify, and solve this algorithm.\n```python\ndef fib(n):\n    class Node:\n        const x = 1\n        import math\n```"
        
        # Low balance ($40 < $100) -> OpenAI (GPT-4o) should be gated/deprioritized
        req = RoutingRequest(
            request_id="test_prov_budget",
            user_id="user_prov_budget",
            org_id="org_test",
            plan_code="team",
            raw_input=prompt,
            mode="premium",
            wallet_balance=Decimal("40"),
        )
        dec = engine.decide(req)
        assert "BUDGET_SENSITIVITY:openai_gpt4o_deprioritized" in dec.routing_reason

    def test_confidence_based_escalation(self):
        engine = get_routing_engine()
        # High complexity prompt
        prompt = "Write a long comprehensive report and detailed guide. We need to prove, verify, and solve this algorithm.\n```python\ndef fib(n):\n    class Node:\n        const x = 1\n        import math\n```"
        
        from services.coordination.runtime_state_machine import get_state_machine, RuntimeState
        fsm = get_state_machine()
        fsm._transition_to(RuntimeState.PRESSURED, "test_conf_esc_pressured")
        
        try:
            req = RoutingRequest(
                request_id="test_conf_esc",
                user_id="user_conf_esc",
                org_id="org_test",
                plan_code="team",
                raw_input=prompt,
                risk_score=0.45, # Lowers initial confidence below 0.70 but bypasses RISK_SOFT downgrade
                wallet_balance=Decimal("100"),
            )
            dec = engine.decide(req)
            assert dec.tier == "mid"
            assert "CONFIDENCE_ESCALATION" in dec.routing_reason
        finally:
            fsm._transition_to(RuntimeState.NORMAL, "reset")

    @pytest.mark.asyncio
    async def test_dedicated_routing_pool_isolation(self):
        engine = get_routing_engine()
        prompt = "Write a long comprehensive report and detailed guide. We need to prove, verify, and solve this algorithm.\n```python\ndef fib(n):\n    class Node:\n        const x = 1\n        import math\n```"
        
        # Freeze all providers in coordinator
        from services.coordination.runtime_coordinator import get_runtime_coordinator
        coord = get_runtime_coordinator()
        await coord.freeze_route("openai", duration_seconds=300)
        await coord.freeze_route("anthropic", duration_seconds=300)
        await coord.freeze_route("gemini", duration_seconds=300)
        await coord.freeze_route("groq", duration_seconds=300)
        await coord.freeze_route("minimax", duration_seconds=300)
        
        try:
            # Dedicated Enterprise request should bypass frozen limitations and decide normally
            req_ent = RoutingRequest(
                request_id="test_ent_dedicated",
                user_id="user_dedicated_pool",
                org_id="org_test",
                plan_code="enterprise",
                raw_input=prompt,
                wallet_balance=Decimal("100"),
            )
            dec_ent = engine.decide(req_ent)
            # Enterprise routes should not be fully degraded to cheap/empty fallback chains
            assert dec_ent.tier == "high"
            assert "COORD_FROZEN" not in dec_ent.routing_reason
        finally:
            await coord.unfreeze_all()

    @pytest.mark.asyncio
    async def test_premium_concurrency_slots(self):
        lim = PremiumConcurrencyLimiter()
        
        # Pro gets 1 slot
        async with lim.guard("user_pro_slots", "pro") as g1:
            assert g1["active"] == 1
            assert g1["limit"] == 1
            
            with pytest.raises(HTTPException) as exc:
                async with lim.guard("user_pro_slots", "pro"):
                    pass
            assert exc.value.status_code == 429

        # Team gets 3 slots
        async with lim.guard("user_team_slots", "team") as gt1:
            assert gt1["active"] == 1
            async with lim.guard("user_team_slots", "team") as gt2:
                assert gt2["active"] == 2
                async with lim.guard("user_team_slots", "team") as gt3:
                    assert gt3["active"] == 3
                    
                    with pytest.raises(HTTPException) as exc:
                        async with lim.guard("user_team_slots", "team"):
                            pass
                    assert exc.value.status_code == 429
