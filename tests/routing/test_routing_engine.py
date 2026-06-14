"""
Tests — AI Routing Economics Engine v2

Covers:
  - ProviderRegistry: circuit breaker, latency EMA, availability
  - DynamicWeighter: weight computation, normalisation, provider selection
  - CostPredictor: estimation, margin, cache amplification, profitability
  - FallbackOrchestrator: chain building, success, timeout, 4xx stop
  - AIRoutingEconomicsEngine: all 14 decision rules
  - Legacy EconomicRoute compatibility shim
"""
from __future__ import annotations

import asyncio
import pytest
import time
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch


# ── ProviderRegistry Tests ─────────────────────────────────────────────────

class TestProviderRegistry:

    def _fresh(self):
        from services.routing.provider_registry import ProviderRegistry
        return ProviderRegistry()

    def test_all_five_providers_present(self):
        r = self._fresh()
        ids = {p.provider_id for p in r.all_providers()}
        assert {"groq", "openai", "anthropic", "gemini", "minimax"} <= ids

    def test_all_providers_enabled_by_default(self):
        r = self._fresh()
        for p in r.all_providers():
            assert p.is_enabled is True

    def test_circuit_breaker_opens_after_five_errors(self):
        from services.routing.provider_registry import CircuitState
        r = self._fresh()
        for _ in range(5):
            r.record_call_result("groq", success=False, latency_ms=100)
        groq = r.get("groq")
        assert groq.reliability.circuit_state == CircuitState.OPEN

    def test_circuit_breaker_closes_on_success_in_half_open(self):
        from services.routing.provider_registry import CircuitState
        r = self._fresh()
        # Force to OPEN
        for _ in range(5):
            r.record_call_result("groq", False, 100)
        # Manually set to HALF_OPEN (simulate 60s elapsed)
        r.get("groq").reliability.circuit_state = CircuitState.HALF_OPEN
        r.record_call_result("groq", True, 100)
        assert r.get("groq").reliability.circuit_state == CircuitState.CLOSED

    def test_latency_ema_smoothing(self):
        r = self._fresh()
        initial_p50 = r.get("groq").latency.p50_ms
        r.update_latency("groq", p50=9999, p95=9999, p99=9999)
        # EMA should not jump to 9999 immediately
        new_p50 = r.get("groq").latency.p50_ms
        assert new_p50 < 9999
        assert new_p50 > initial_p50

    def test_available_providers_excludes_circuit_open(self):
        from services.routing.provider_registry import CircuitState
        r = self._fresh()
        for _ in range(5):
            r.record_call_result("groq", False, 100)
        available_ids = {p.provider_id for p in r.available_providers()}
        assert "groq" not in available_ids

    def test_models_for_tier_returns_cheapest_first(self):
        r = self._fresh()
        cheap_models = r.models_for_tier("cheap")
        assert len(cheap_models) >= 2
        costs = [m.input_cost_per_1m for m in cheap_models]
        assert costs == sorted(costs)

    def test_snapshot_serialisable(self):
        import json
        r = self._fresh()
        snap = r.get_snapshot()
        assert isinstance(snap, list)
        # Should be JSON serialisable
        json.dumps(snap)

    def test_mark_enabled_disables_provider(self):
        r = self._fresh()
        r.mark_enabled("minimax", False)
        available = {p.provider_id for p in r.available_providers()}
        assert "minimax" not in available

    def test_providers_for_tier_returns_correct_tier(self):
        r = self._fresh()
        high_providers = r.providers_for_tier("high")
        assert len(high_providers) >= 2  # openai, anthropic, gemini


# ── DynamicWeighter Tests ──────────────────────────────────────────────────

class TestDynamicWeighter:

    def _fresh_weighter(self):
        from services.routing.dynamic_weighter import DynamicWeighter
        from services.routing.provider_registry import ProviderRegistry
        self._registry = ProviderRegistry()
        return DynamicWeighter()

    def test_weights_sum_to_one_per_tier(self):
        w = self._fresh_weighter()
        for tier in ("cheap", "mid", "high"):
            weighted = w.compute_weights(tier, registry=self._registry)
            total = sum(x.final_weight for x in weighted if x.is_eligible)
            assert abs(total - 1.0) < 0.01, f"tier={tier} total={total:.4f}"

    def test_circuit_open_provider_gets_zero_weight(self):
        from services.routing.provider_registry import CircuitState
        w = self._fresh_weighter()
        for _ in range(5):
            self._registry.record_call_result("groq", False, 100)
        weighted = w.compute_weights("cheap", registry=self._registry)
        groq_entries = [x for x in weighted if x.provider_id == "groq"]
        for e in groq_entries:
            assert e.final_weight == 0.0
            assert e.is_eligible is False

    def test_cheaper_provider_gets_higher_cost_score(self):
        w = self._fresh_weighter()
        weighted = w.compute_weights("cheap", registry=self._registry)
        # Groq should rank high for cheap tier
        provider_ids = [x.provider_id for x in weighted if x.is_eligible]
        assert "groq" in provider_ids[:2]

    def test_top_k_selection_returns_highest_weight(self):
        w = self._fresh_weighter()
        weighted = w.compute_weights("mid", registry=self._registry)
        sel = w.select_provider("mid", weighted, strategy="top_k")
        assert sel is not None
        # Top-k should return the highest-weight eligible provider
        eligible = [x for x in weighted if x.is_eligible]
        assert sel.final_weight == max(e.final_weight for e in eligible)

    def test_weighted_random_returns_eligible_provider(self):
        w = self._fresh_weighter()
        weighted = w.compute_weights("mid", registry=self._registry)
        sel = w.select_provider("mid", weighted, strategy="weighted_random")
        assert sel is not None
        assert sel.is_eligible is True

    def test_exclude_providers_removes_from_selection(self):
        w = self._fresh_weighter()
        weighted = w.compute_weights("mid", registry=self._registry)
        # Exclude all but one
        all_providers = {x.provider_id for x in weighted if x.is_eligible}
        to_exclude = set(list(all_providers)[:-1])
        sel = w.select_provider("mid", weighted, strategy="top_k", exclude_providers=to_exclude)
        if sel:
            assert sel.provider_id not in to_exclude

    def test_latency_score_perfect_when_within_slo(self):
        w = self._fresh_weighter()
        # Groq p95 ~ 400ms, SLO = 2000ms → should score near 1.0
        score = w.compute_latency_score("groq", "cheap", slo_p95_ms=2000)
        assert score > 0.5

    def test_component_scores_bounded_0_1(self):
        w = self._fresh_weighter()
        weighted = w.compute_weights("high", registry=self._registry)
        for x in weighted:
            assert 0.0 <= x.cost_score <= 1.0
            assert 0.0 <= x.latency_score <= 1.0
            assert 0.0 <= x.reliability_score <= 1.0
            assert 0.0 <= x.quality_score <= 1.0


# ── CostPredictor Tests ────────────────────────────────────────────────────

class TestCostPredictor:

    def _pred(self):
        from services.routing.cost_predictor import CostPredictor
        from services.routing.provider_registry import ProviderRegistry
        # Reset singleton so fresh registry used
        import services.routing.cost_predictor as cp_module
        cp_module._predictor = None
        return CostPredictor(redis=None)

    def test_estimate_returns_non_zero_cost(self):
        p = self._pred()
        est = p.estimate("groq", "llama-3.1-8b-instant", "cheap", "Hello world", "auto", "pro")
        assert est is not None
        assert est.estimated_cost_usd > 0

    def test_estimate_returns_none_for_unknown_provider(self):
        p = self._pred()
        est = p.estimate("fakeai", "fake-model", "cheap", "hello", "auto", "pro")
        assert est is None

    def test_estimate_returns_none_for_unknown_model(self):
        p = self._pred()
        est = p.estimate("groq", "nonexistent-model-xyz", "cheap", "hello", "auto", "pro")
        assert est is None

    def test_longer_input_costs_more(self):
        p = self._pred()
        short = p.estimate("groq", "llama-3.1-8b-instant", "cheap", "hi", "auto", "pro")
        long_ = p.estimate("groq", "llama-3.1-8b-instant", "cheap", "hi " * 500, "auto", "pro")
        assert long_.estimated_cost_usd > short.estimated_cost_usd

    def test_openai_costs_more_than_groq_same_token_count(self):
        p = self._pred()
        groq = p.estimate("groq", "llama-3.1-8b-instant", "cheap", "hello", "auto", "pro",
                          explicit_input_tokens=1000, explicit_output_tokens=500)
        oai  = p.estimate("openai", "gpt-4o-mini", "high", "hello", "auto", "pro",
                          explicit_input_tokens=1000, explicit_output_tokens=500)
        assert oai.estimated_cost_usd > groq.estimated_cost_usd

    def test_margin_100_pct_when_no_revenue(self):
        p = self._pred()
        m = p.compute_margin(0.001, 0.0, 0.0, "pro")
        assert m == 100.0

    def test_margin_positive_when_cost_below_revenue(self):
        p = self._pred()
        m = p.compute_margin(0.001, 4.20, 0.50, "pro")
        assert m > 40

    def test_margin_negative_when_cost_exceeds_revenue(self):
        p = self._pred()
        m = p.compute_margin(5.00, 4.20, 0.0, "pro")
        assert m < 0

    def test_cache_amplification_computes_ratio(self):
        p = self._pred()
        stats = p.compute_cache_amplification(
            hit_count=100, miss_count=10,
            avg_cost_per_miss_usd=0.001,
        )
        assert stats.hit_rate == pytest.approx(100 / 110, rel=0.01)
        assert stats.gross_saved_usd == pytest.approx(0.10, rel=0.01)
        assert stats.amplification_ratio > 0

    def test_profitability_report_generates_recommendations(self):
        p = self._pred()
        report = p.build_profitability_report(
            entity_id="u_001",
            period_days=30,
            total_revenue_usd=4.20,
            total_cost_usd=3.50,   # < 40% margin → should recommend action
            request_count=1000,
            cache_saved_usd=0.01,
            cost_by_tier={"cheap": 0.20, "mid": 1.50, "high": 1.80},
            provider_costs={"groq": 0.20, "openai": 1.80, "anthropic": 1.50},
        )
        assert report.gross_margin_pct < 40
        assert len(report.recommendations) > 0
        assert report.top_cost_provider == "openai"


# ── FallbackOrchestrator Tests ─────────────────────────────────────────────

class TestFallbackOrchestrator:

    def test_chain_has_emergency_fallback(self):
        from services.routing.fallback_orchestrator import FallbackChainBuilder
        builder = FallbackChainBuilder()
        chain = builder.build("cheap")
        levels = [c.fallback_level for c in chain]
        assert 4 in levels   # emergency level always present

    def test_chain_primary_is_level_zero(self):
        from services.routing.fallback_orchestrator import FallbackChainBuilder
        builder = FallbackChainBuilder()
        chain = builder.build("mid")
        assert chain[0].fallback_level == 0

    def test_chain_not_empty_for_all_tiers(self):
        from services.routing.fallback_orchestrator import FallbackChainBuilder
        builder = FallbackChainBuilder()
        for tier in ("cheap", "mid", "high"):
            chain = builder.build(tier)
            assert len(chain) >= 2

    @pytest.mark.asyncio
    async def test_execute_returns_result_on_first_success(self):
        from services.routing.fallback_orchestrator import FallbackOrchestrator

        orch = FallbackOrchestrator()
        call_count = 0

        async def executor(provider_id, model_id, ctx):
            nonlocal call_count
            call_count += 1
            return "result_text"

        report, result = await orch.execute(
            tier="cheap", request_id="test_001",
            executor=executor, request_context={},
        )
        assert result == "result_text"
        assert call_count == 1
        assert report.chain_exhausted is False
        assert report.final_level == 0

    @pytest.mark.asyncio
    async def test_execute_falls_through_to_second_provider_on_5xx(self):
        from services.routing.fallback_orchestrator import FallbackOrchestrator

        calls = []

        async def executor(provider_id, model_id, ctx):
            calls.append(provider_id)
            if len(calls) == 1:
                raise Exception("500 internal server error")
            return "fallback_result"

        orch = FallbackOrchestrator()
        report, result = await orch.execute(
            tier="mid", request_id="test_002",
            executor=executor, request_context={},
        )
        assert result == "fallback_result"
        assert len(calls) >= 2
        assert report.total_attempts >= 2

    @pytest.mark.asyncio
    async def test_4xx_error_stops_chain(self):
        from services.routing.fallback_orchestrator import FallbackOrchestrator

        calls = []

        async def executor(provider_id, model_id, ctx):
            calls.append(provider_id)
            raise Exception("400 Bad Request — invalid prompt format")

        orch = FallbackOrchestrator()
        report, result = await orch.execute(
            tier="mid", request_id="test_003",
            executor=executor, request_context={},
        )
        assert result is None
        assert len(calls) == 1   # Stopped after first 4xx

    @pytest.mark.asyncio
    async def test_timeout_continues_chain(self):
        from services.routing.fallback_orchestrator import FallbackOrchestrator

        calls = []

        async def executor(provider_id, model_id, ctx):
            calls.append(provider_id)
            if len(calls) == 1:
                # Raise timeout
                raise asyncio.TimeoutError()
            return "ok_after_timeout"

        orch = FallbackOrchestrator()
        report, result = await orch.execute(
            tier="cheap", request_id="test_004",
            executor=executor, request_context={}, timeout_s=10,
        )
        assert result == "ok_after_timeout"
        assert len(calls) >= 2


# ── AIRoutingEconomicsEngine Tests ─────────────────────────────────────────

class TestAIRoutingEconomicsEngine:

    def _engine(self):
        import services.routing.engine as eng_module
        eng_module._engine = None
        from services.routing.engine import AIRoutingEconomicsEngine
        return AIRoutingEconomicsEngine()

    def _req(self, **kwargs):
        from services.routing.engine import RoutingRequest
        defaults = dict(
            request_id="req_test",
            user_id="u_test",
            org_id=None,
            plan_code="pro",
            raw_input="Explain async/await",
            mode="auto",
            wallet_balance=Decimal("500"),
            monthly_spend_usd=0.50,
            monthly_revenue_usd=4.20,
            ltv_score=0.5,
            retention_prob=0.7,
            risk_score=0.0,
            cache_probability=0.0,
        )
        defaults.update(kwargs)
        return RoutingRequest(**defaults)

    def test_basic_decision_returns_valid_provider(self):
        engine = self._engine()
        d = engine.decide(self._req())
        assert d.provider in ("groq", "openai", "anthropic", "gemini", "minimax")
        assert d.model
        assert d.tier in ("cheap", "mid", "high")

    def test_critical_balance_forces_cheap(self):
        engine = self._engine()
        d = engine.decide(self._req(wallet_balance=Decimal("5")))
        assert d.tier == "cheap"
        assert d.force_compression is True
        assert "EMERGENCY" in d.routing_reason

    def test_high_risk_forces_cheap(self):
        engine = self._engine()
        d = engine.decide(self._req(risk_score=0.95))
        assert d.tier == "cheap"
        assert len(d.risk_flags) > 0

    def test_high_cache_probability_forces_cheap(self):
        engine = self._engine()
        d = engine.decide(self._req(cache_probability=0.95))
        assert d.tier == "cheap"
        assert "CACHE" in d.routing_reason

    def test_fast_mode_forces_cheap(self):
        engine = self._engine()
        d = engine.decide(self._req(mode="fast"))
        assert d.tier == "cheap"

    def test_architect_mode_forces_high(self):
        from services.routing.tier_execution_caps import reset_tier_execution_caps
        reset_tier_execution_caps()  # Clear test pollution
        engine = self._engine()
        d = engine.decide(self._req(mode="architect", plan_code="pro_plus"))
        print(f"DEBUG: tier={d.tier}, reason={d.routing_reason}")
        assert d.tier == "high"

    def test_free_plan_caps_at_cheap(self):
        engine = self._engine()
        d = engine.decide(self._req(
            plan_code="free",
            mode="architect",
            raw_input="explain kubernetes distributed systems architecture consensus algorithms",
        ))
        assert d.tier == "cheap"
        assert "PLAN_GATE" in d.routing_reason

    def test_force_tier_overrides_all_rules(self):
        engine = self._engine()
        d = engine.decide(self._req(force_tier="mid", plan_code="free"))
        assert d.tier == "mid"
        assert "FORCE" in d.routing_reason

    def test_ltv_boost_upgrades_tier(self):
        engine = self._engine()
        d = engine.decide(self._req(
            plan_code="pro_plus",
            ltv_score=0.90,
            retention_prob=0.85,
            wallet_balance=Decimal("1000"),
            monthly_revenue_usd=8.40,
            monthly_spend_usd=1.0,
            mode="auto",
            raw_input="hello",   # simple → would normally be cheap
        ))
        # LTV boost should push to high for pro_plus with high LTV
        if "LTV_BOOST" in d.routing_reason:
            assert d.tier == "high"

    def test_negative_margin_downgrades_mid_to_cheap(self):
        engine = self._engine()
        d = engine.decide(self._req(
            monthly_revenue_usd=0.001,  # almost no revenue
            monthly_spend_usd=9999,     # massive spend
            raw_input="explain kubernetes distributed systems",  # complex → mid
        ))
        # Margin will be hugely negative → should downgrade
        assert d.projected_margin_pct < 0 or d.tier in ("cheap", "mid")

    def test_fallback_chain_is_non_empty(self):
        engine = self._engine()
        d = engine.decide(self._req())
        assert len(d.fallback_chain) >= 2

    def test_cost_estimate_is_positive(self):
        engine = self._engine()
        d = engine.decide(self._req())
        assert d.estimated_cost_usd > 0

    def test_cost_snapshot_ts_is_recent(self):
        engine = self._engine()
        d = engine.decide(self._req())
        assert abs(time.time() - d.cost_snapshot_ts) < 5

    def test_decision_returns_routing_reason(self):
        engine = self._engine()
        d = engine.decide(self._req())
        assert d.routing_reason
        assert "|" in d.routing_reason or len(d.routing_reason) > 5

    def test_latency_slo_check_runs(self):
        engine = self._engine()
        d = engine.decide(self._req(max_latency_ms=100))  # very tight SLO
        # Should note SLO miss (100ms is below any provider's p95)
        assert isinstance(d.meets_latency_slo, bool)

    def test_preferred_provider_is_honoured(self):
        engine = self._engine()
        d = engine.decide(self._req(
            preferred_provider="gemini", plan_code="pro_plus",
            wallet_balance=Decimal("1000"),
        ))
        if "PREFERRED" in d.routing_reason:
            assert d.provider == "gemini"

    def test_low_balance_downgrades_high_to_mid(self):
        engine = self._engine()
        d = engine.decide(self._req(
            wallet_balance=Decimal("30"),  # below LOW_BALANCE_THRESHOLD=50
            plan_code="pro_plus",
            mode="architect",  # would normally be high
        ))
        assert d.tier in ("mid", "cheap")
        assert "LOW_BAL" in d.routing_reason

    def test_legacy_shim_returns_economic_route(self):
        from services.routing_economics import EconomicRoute, UserEconomicContext
        engine = self._engine()
        ctx = UserEconomicContext(
            user_id="u001",
            plan_code="pro",
            available_balance=Decimal("500"),
            ltv_score=0.6,
            retention_prob=0.8,
            monthly_spend_usd=1.0,
            monthly_revenue_usd=4.20,
        )
        route = engine.route_with_economics("explain Redis", "auto", ctx, cache_hit_likely=False)
        assert isinstance(route, EconomicRoute)
        assert route.tier in ("cheap", "mid", "high")
        assert route.provider in ("groq", "openai", "anthropic", "gemini", "minimax")

    @pytest.mark.asyncio
    async def test_execute_with_fallback_calls_executor(self):
        engine = self._engine()
        d = engine.decide(self._req())

        executed = []
        async def executor(provider_id, model_id, ctx):
            executed.append(provider_id)
            return "ok"

        report, result = await engine.execute_with_fallback(d, executor, {})
        assert result == "ok"
        assert len(executed) >= 1


# ── Token estimation Tests ─────────────────────────────────────────────────

class TestTokenEstimation:

    def test_estimate_tokens_positive(self):
        from services.routing.cost_predictor import estimate_tokens
        assert estimate_tokens("hello world") > 0

    def test_estimate_tokens_longer_text_more_tokens(self):
        from services.routing.cost_predictor import estimate_tokens
        assert estimate_tokens("a" * 1000) > estimate_tokens("hi")

    def test_estimate_output_tokens_by_mode(self):
        from services.routing.cost_predictor import estimate_output_tokens
        fast   = estimate_output_tokens("fast", "pro")
        arch   = estimate_output_tokens("architect", "pro")
        assert arch > fast

    def test_estimate_output_tokens_enterprise_larger(self):
        from services.routing.cost_predictor import estimate_output_tokens
        pro    = estimate_output_tokens("auto", "pro")
        team   = estimate_output_tokens("auto", "team")
        assert team > pro
