"""
Unit tests for Complexity Scorer, Tier Execution Caps, Output Governor, and Stream Monitor.
"""
import pytest
from services.routing.complexity_scorer import get_complexity_scorer, ComplexityScorer
from services.routing.tier_execution_caps import get_tier_execution_caps, TierExecutionCaps
from services.routing.output_governor import get_output_governor, OutputGovernor
from services.routing.stream_monitor import StreamMonitor

class TestFinancialRiskControls:
    def test_complexity_scorer_simple(self):
        scorer = get_complexity_scorer()
        # Simple prompt
        res = scorer.classify("Hi there")
        assert res.recommended_tier == "cheap"
        assert res.score < 0.25

    def test_complexity_scorer_code(self):
        scorer = get_complexity_scorer()
        # Programming constructs prompt
        prompt = """
        def fib(n):
            if n <= 1: return n
            return fib(n-1) + fib(n-2)
        """
        res = scorer.classify(prompt)
        assert res.recommended_tier in ("mid", "high")
        assert res.dimension_scores["code_density"] > 0.1

    def test_complexity_scorer_reasoning(self):
        scorer = get_complexity_scorer()
        prompt = "Prove that there are infinitely many primes step-by-step."
        res = scorer.classify(prompt)
        assert res.dimension_scores["reasoning_depth"] > 0.1

    def test_tier_execution_caps(self):
        # Create fresh instance of caps
        caps = TierExecutionCaps(window_size=10)
        
        # Free plan should NEVER allow premium routing
        assert caps.is_premium_allowed_sync("user_free", "free") is False

        # Pro plan cap is 10%
        # Let's record 10 clean (non-premium) decisions
        for _ in range(10):
            caps.record_routing_decision("user_pro", "pro", is_premium=False)
        assert caps.is_premium_allowed_sync("user_pro", "pro") is True

        # Now record premium decisions to exceed the 10% limit
        caps.record_routing_decision("user_pro", "pro", is_premium=True)
        caps.record_routing_decision("user_pro", "pro", is_premium=True)
        assert caps.is_premium_allowed_sync("user_pro", "pro") is False

    def test_output_governor_limits(self):
        gov = get_output_governor()
        # Test base caps
        assert gov.get_max_output_tokens("free") == 512
        assert gov.get_max_output_tokens("pro") == 2048
        assert gov.get_max_output_tokens("team") == 4096

    def test_output_governor_adaptive(self):
        gov = get_output_governor()
        # NORMAL state
        base_cap = gov.get_max_output_tokens("pro", system_state="NORMAL")
        
        # PRESSURED state should apply a 50% discount
        pressured_cap = gov.get_max_output_tokens("pro", system_state="PRESSURED")
        assert pressured_cap == int(base_cap * 0.5)

        # Active retry storm should apply another 50% discount
        storm_cap = gov.get_max_output_tokens("pro", system_state="PRESSURED", is_retry_storm=True)
        assert storm_cap == int(pressured_cap * 0.5)

    def test_stream_monitor_budget(self):
        # Max tokens = 5
        monitor = StreamMonitor(max_tokens=5)
        for i in range(4):
            should_term, reason = monitor.check_chunk(f"token_{i}")
            assert not should_term
            assert reason is None

        # Exceed limit
        should_term, reason = monitor.check_chunk("token_5")
        assert should_term
        assert "budget_exceeded" in reason

    def test_stream_monitor_repetition_consecutive(self):
        # Runaway loop detection
        monitor = StreamMonitor(max_tokens=100)
        for _ in range(7):
            should_term, reason = monitor.check_chunk("ha")
            assert not should_term

        should_term, reason = monitor.check_chunk("ha")
        assert should_term
        assert "runaway_consecutive_repetition" in reason

    def test_stream_monitor_repetition_sequence(self):
        # Runaway alternating sequence detection (e.g. ab ab ab ab ab ab)
        monitor = StreamMonitor(max_tokens=100)
        sequence = ["a", "b"] * 6
        for token in sequence[:-1]:
            should_term, reason = monitor.check_chunk(token)
            assert not should_term

        should_term, reason = monitor.check_chunk(sequence[-1])
        assert should_term
        assert "runaway_sequence_repetition" in reason

    def test_routing_confidence_high(self):
        from services.routing.engine import get_routing_engine, RoutingRequest
        engine = get_routing_engine()
        
        # Cache hit likely -> high confidence
        req = RoutingRequest(
            request_id="test_conf_1",
            user_id="user_test",
            org_id="org_test",
            plan_code="pro",
            raw_input="Explain OAuth2 code flow",
            cache_probability=0.85
        )
        decision = engine.decide(req)
        assert decision.routing_confidence >= 0.90

    def test_routing_confidence_low(self):
        from services.routing.engine import get_routing_engine, RoutingRequest
        engine = get_routing_engine()
        
        # Elevated risk -> reduced confidence
        req = RoutingRequest(
            request_id="test_conf_2",
            user_id="user_test",
            org_id="org_test",
            plan_code="pro",
            raw_input="Explain OAuth2 code flow",
            risk_score=0.60
        )
        decision = engine.decide(req)
        # Should be penalized because of elevated risk score
        assert decision.routing_confidence < 0.90

    def test_runtime_modes_fast(self):
        from services.routing.engine import get_routing_engine, RoutingRequest
        engine = get_routing_engine()
        
        req = RoutingRequest(
            request_id="test_mode_fast",
            user_id="user_test",
            org_id="org_test",
            plan_code="pro",
            raw_input="hi",
            mode="fast"
        )
        decision = engine.decide(req)
        # Fast mode should restrict to cheap tier
        assert decision.tier == "cheap"
        assert "fast" in decision.routing_reason

    def test_runtime_modes_premium(self):
        from services.routing.engine import get_routing_engine, RoutingRequest
        engine = get_routing_engine()
        
        req = RoutingRequest(
            request_id="test_mode_premium",
            user_id="user_test",
            org_id="org_test",
            plan_code="team",
            raw_input="Write a long comprehensive report and detailed guide. We need to prove, verify, and solve this algorithm.\n```python\ndef fib(n):\n    class Node:\n        const x = 1\n        import math\n```",
            mode="premium",
            wallet_balance=40  # Low balance (Normally <50 forces mid/cheap downgrade)
        )
        decision = engine.decide(req)
        # Premium mode should bypass low-balance downgrade to cheap/mid, keeping it high complexity
        assert decision.tier == "high"
        assert "premium" in decision.routing_reason

    @pytest.mark.asyncio
    async def test_async_cold_path_telemetry(self):
        from services.routing.engine import get_routing_engine, RoutingRequest
        import asyncio
        engine = get_routing_engine()
        
        req = RoutingRequest(
            request_id="test_async_telemetry",
            user_id="user_test",
            org_id="org_test",
            plan_code="pro",
            raw_input="hi",
        )
        decision = engine.decide(req)
        
        # Test execute_with_fallback safely triggers async telemetry task
        # Mocking fallback executor
        class DummyExecutor:
            async def execute(self, *args, **kwargs):
                return "dummy_result"
        
        # Ensure it runs cleanly without errors
        res = await engine.execute_with_fallback(decision, DummyExecutor(), {})
        # telemetries are dispatched asynchronously in background
        await asyncio.sleep(0.05)
        assert res is not None

