"""
tests/test_p1_to_p5_simulation.py
──────────────────────────────────
Comprehensive simulation tests for all 5 priorities:
  P1 — Policy Precedence Graph
  P2 — Runtime State Machine
  P3 — Replay Harness
  P4 — Economic Stability Layer
  P5 — Explainability Engine
"""
from __future__ import annotations
import asyncio
import pytest
import time


# ══════════════════════════════════════════════════════════════════════════════
# P1 — Policy Precedence Graph
# ══════════════════════════════════════════════════════════════════════════════

class TestPrecedenceGraph:
    """6-layer deterministic conflict resolution."""

    def _make_candidate(self, provider_id, tier="mid", eligible=True, weight=1.0):
        from services.routing.precedence_graph import RouteCandidate
        return RouteCandidate(
            provider_id=provider_id,
            model_id=f"{provider_id}-model",
            tier=tier,
            is_eligible=eligible,
            weight=weight,
        )

    def _make_req(self, plan_code="pro", preferred=None, max_latency=None, region="global"):
        class _Req:
            pass
        r = _Req()
        r.plan_code = plan_code
        r.preferred_provider = preferred
        r.max_latency_ms = max_latency
        r.region = region
        return r

    def test_layer_labels_are_ordered(self):
        from services.routing.precedence_graph import PrecedenceLayer
        assert PrecedenceLayer.EMERGENCY < PrecedenceLayer.COMPLIANCE
        assert PrecedenceLayer.COMPLIANCE < PrecedenceLayer.AVAILABILITY
        assert PrecedenceLayer.AVAILABILITY < PrecedenceLayer.USER_PREF
        assert PrecedenceLayer.USER_PREF < PrecedenceLayer.PROFITABILITY
        assert PrecedenceLayer.PROFITABILITY < PrecedenceLayer.OPTIMIZATION

    @pytest.mark.asyncio
    async def test_frozen_provider_excluded_at_emergency_layer(self):
        from services.routing.precedence_graph import PrecedenceGraph
        from services.coordination.runtime_coordinator import RuntimeCoordinatorService

        coord = RuntimeCoordinatorService()
        await coord.freeze_route("openai", duration_seconds=120)

        candidates = [
            self._make_candidate("openai"),
            self._make_candidate("groq"),
        ]
        req = self._make_req()
        graph = PrecedenceGraph()
        result, trace = graph.resolve(req, candidates, coordinator=coord)

        openai_c = next(c for c in result if c.provider_id == "openai")
        groq_c   = next(c for c in result if c.provider_id == "groq")

        assert not openai_c.is_eligible, "openai must be frozen by Emergency layer"
        assert groq_c.is_eligible, "groq must remain eligible"

    @pytest.mark.asyncio
    async def test_safety_net_prevents_all_candidates_excluded(self):
        """If a layer would zero out all candidates, it is rolled back."""
        from services.routing.precedence_graph import PrecedenceGraph, PrecedenceLayer
        from services.coordination.runtime_coordinator import RuntimeCoordinatorService

        # Freeze ALL providers
        coord = RuntimeCoordinatorService()
        await coord.freeze_route("openai", 60)
        await coord.freeze_route("groq", 60)

        candidates = [
            self._make_candidate("openai"),
            self._make_candidate("groq"),
        ]
        req = self._make_req()
        graph = PrecedenceGraph()
        result, trace = graph.resolve(req, candidates, coordinator=coord)

        # Safety net must have restored eligibility
        eligible = [c for c in result if c.is_eligible]
        assert len(eligible) >= 1, "Safety net must preserve at least one candidate"

        safety_entries = [e for e in trace if e.action == "safety_net"]
        assert len(safety_entries) >= 1, "Safety net entry must appear in trace"

    def test_preferred_provider_gets_weight_boost(self):
        from services.routing.precedence_graph import PrecedenceGraph
        from services.coordination.runtime_coordinator import RuntimeCoordinatorService

        coord = RuntimeCoordinatorService()
        candidates = [
            self._make_candidate("openai", weight=1.0),
            self._make_candidate("groq", weight=1.0),
        ]
        req = self._make_req(preferred="openai")
        graph = PrecedenceGraph()
        result, trace = graph.resolve(req, candidates, coordinator=coord)

        openai_c = next(c for c in result if c.provider_id == "openai")
        groq_c   = next(c for c in result if c.provider_id == "groq")

        assert openai_c.weight > groq_c.weight, "Preferred provider must have higher weight"

    def test_trace_contains_entries_for_each_active_layer(self):
        from services.routing.precedence_graph import PrecedenceGraph
        from services.coordination.runtime_coordinator import RuntimeCoordinatorService

        coord = RuntimeCoordinatorService()
        candidates = [self._make_candidate("openai"), self._make_candidate("groq")]
        req = self._make_req()
        graph = PrecedenceGraph()
        _, trace = graph.resolve(req, candidates, coordinator=coord)

        layer_labels = {e.layer_label for e in trace}
        assert len(layer_labels) >= 3, f"Expected ≥3 distinct layers in trace, got: {layer_labels}"

    def test_explanation_entries_have_human_labels(self):
        from services.routing.precedence_graph import ExplanationEntry, PrecedenceLayer
        e = ExplanationEntry(
            layer=PrecedenceLayer.EMERGENCY,
            layer_label="Emergency",
            action="excluded",
            provider="openai",
            reason="route frozen",
        )
        label = e.human_label()
        assert "openai" in label
        assert "Emergency" in label


# ══════════════════════════════════════════════════════════════════════════════
# P2 — Runtime State Machine
# ══════════════════════════════════════════════════════════════════════════════

class TestRuntimeStateMachine:

    def _fresh_sm(self):
        from services.coordination.runtime_state_machine import RuntimeStateMachine
        return RuntimeStateMachine(redis_client=None)

    def test_initial_state_is_normal(self):
        sm = self._fresh_sm()
        from services.coordination.runtime_state_machine import RuntimeState
        assert sm.current_state() == RuntimeState.NORMAL

    @pytest.mark.asyncio
    async def test_normal_to_degraded_transition(self):
        from services.coordination.runtime_state_machine import RuntimeState
        sm = self._fresh_sm()
        state = await sm.evaluate(degraded_provider_count=1)
        assert state == RuntimeState.DEGRADED

    @pytest.mark.asyncio
    async def test_degraded_to_normal_recovery(self):
        from services.coordination.runtime_state_machine import RuntimeState
        sm = self._fresh_sm()
        await sm.evaluate(degraded_provider_count=1)  # → DEGRADED
        state = await sm.evaluate(degraded_provider_count=0)  # → NORMAL
        assert state == RuntimeState.NORMAL

    @pytest.mark.asyncio
    async def test_degraded_to_pressured_on_high_error_rate(self):
        from services.coordination.runtime_state_machine import RuntimeState
        sm = self._fresh_sm()
        await sm.evaluate(degraded_provider_count=1)        # → DEGRADED
        state = await sm.evaluate(
            degraded_provider_count=1, error_rate=0.20      # → PRESSURED
        )
        assert state == RuntimeState.PRESSURED

    @pytest.mark.asyncio
    async def test_pressured_to_emergency_when_all_frozen(self):
        from services.coordination.runtime_state_machine import RuntimeState, PRIMARY_PROVIDERS
        sm = self._fresh_sm()
        await sm.evaluate(degraded_provider_count=1)
        await sm.evaluate(degraded_provider_count=1, error_rate=0.20)
        state = await sm.evaluate(
            degraded_provider_count=3,
            error_rate=0.25,
            primary_providers_frozen=len(PRIMARY_PROVIDERS),  # all frozen
        )
        assert state == RuntimeState.EMERGENCY

    @pytest.mark.asyncio
    async def test_emergency_to_recovery_when_primary_unfreezes(self):
        from services.coordination.runtime_state_machine import RuntimeState, PRIMARY_PROVIDERS
        sm = self._fresh_sm()
        await sm.evaluate(degraded_provider_count=1)
        await sm.evaluate(degraded_provider_count=1, error_rate=0.20)
        await sm.evaluate(primary_providers_frozen=len(PRIMARY_PROVIDERS))
        # One primary unfreezes
        state = await sm.evaluate(primary_providers_frozen=len(PRIMARY_PROVIDERS) - 1)
        assert state == RuntimeState.RECOVERY

    @pytest.mark.asyncio
    async def test_admin_force_state(self):
        from services.coordination.runtime_state_machine import RuntimeState
        sm = self._fresh_sm()
        await sm.force_state(RuntimeState.EMERGENCY, reason="test_admin")
        assert sm.current_state() == RuntimeState.EMERGENCY

    def test_behaviour_matrix_all_states(self):
        from services.coordination.runtime_state_machine import RuntimeState, STATE_BEHAVIOUR
        for state in RuntimeState:
            b = STATE_BEHAVIOUR[state]
            assert "max_tier" in b
            assert "free_throttle" in b
            assert "retry_budget_factor" in b
            assert 0 < b["retry_budget_factor"] <= 1.0

    def test_snapshot_contains_all_fields(self):
        sm = self._fresh_sm()
        snap = sm.snapshot()
        assert "state" in snap
        assert "max_tier" in snap
        assert "seconds_in_state" in snap
        assert "description" in snap["state_description"] or isinstance(snap["state_description"], str)

    @pytest.mark.asyncio
    async def test_recovery_re_escalates_on_pressure(self):
        """If conditions worsen during RECOVERY, it transitions back to PRESSURED."""
        from services.coordination.runtime_state_machine import RuntimeState, PRIMARY_PROVIDERS
        sm = self._fresh_sm()
        await sm.evaluate(degraded_provider_count=1)
        await sm.evaluate(degraded_provider_count=1, error_rate=0.20)
        await sm.evaluate(primary_providers_frozen=len(PRIMARY_PROVIDERS))
        await sm.evaluate(primary_providers_frozen=1)  # → RECOVERY
        # Conditions worsen again
        state = await sm.evaluate(
            primary_providers_frozen=1,
            error_rate=0.20,
            concurrency_pct=0.80
        )
        assert state == RuntimeState.PRESSURED


# ══════════════════════════════════════════════════════════════════════════════
# P3 — Replay Harness
# ══════════════════════════════════════════════════════════════════════════════

class TestReplayHarness:

    def _make_trace(self, **kwargs):
        from services.coordination.replay_harness import RequestTrace
        defaults = dict(
            request_id="t1", timestamp=time.time(),
            runtime_state="NORMAL", input_hash="abc",
            plan_code="pro", preferred_provider=None,
            region="global", provider="openai",
            model="gpt-4o", tier="high",
            cost_usd=0.001, margin_pct=45.0,
            latency_p95=1200.0, degraded=False,
            reasons="complexity=0.8→high",
        )
        defaults.update(kwargs)
        return RequestTrace(**defaults)

    def test_trace_recorder_appends_and_retrieves(self):
        from services.coordination.replay_harness import TraceRecorder

        class _FakeDecision:
            request_id = "req_1"
            provider = "openai"; model = "gpt-4o"; tier = "high"
            estimated_cost_usd = 0.001; projected_margin_pct = 45.0
            predicted_latency_p95_ms = 1200.0; degraded = False
            routing_reason = "complexity=0.8→high"

        recorder = TraceRecorder(max_size=10)
        recorder.record(_FakeDecision(), plan_code="pro")
        assert len(recorder) == 1
        traces = recorder.get_traces()
        assert traces[0].request_id == "req_1"

    def test_recorder_respects_ring_buffer_size(self):
        from services.coordination.replay_harness import TraceRecorder

        class _FakeDecision:
            provider = "openai"; model = "gpt-4o"; tier = "high"
            estimated_cost_usd = 0.001; projected_margin_pct = 45.0
            predicted_latency_p95_ms = 1200.0; degraded = False
            routing_reason = "test"

        recorder = TraceRecorder(max_size=5)
        for i in range(10):
            d = _FakeDecision()
            d.request_id = f"req_{i}"
            recorder.record(d)
        assert len(recorder) == 5  # ring buffer capped

    def test_built_in_scenario_outage_all_primaries(self):
        from services.coordination.replay_harness import ReplayHarness
        harness = ReplayHarness()
        traces = harness._scenario_all_primaries_down()
        assert len(traces) == 20
        assert all(t.runtime_state == "EMERGENCY" for t in traces)
        assert all(t.provider == "groq" for t in traces)

    def test_built_in_scenario_retry_storm(self):
        from services.coordination.replay_harness import ReplayHarness
        harness = ReplayHarness()
        traces = harness._scenario_retry_storm()
        assert len(traces) == 15
        assert all("RETRY_INFLATION" in t.reasons for t in traces)

    def test_built_in_scenario_margin_collapse(self):
        from services.coordination.replay_harness import ReplayHarness
        harness = ReplayHarness()
        traces = harness._scenario_margin_collapse()
        assert all(t.margin_pct < 0 for t in traces)

    def test_built_in_scenario_cache_poisoning(self):
        from services.coordination.replay_harness import ReplayHarness
        harness = ReplayHarness()
        traces = harness._scenario_cache_poisoning()
        assert all("CACHE" in t.reasons for t in traces)

    def test_replay_result_reports_are_structured(self):
        from services.coordination.replay_harness import ReplayResult
        result = ReplayResult(total_traces=10, matched=8, regressions=2)
        report = result.regression_report()
        assert "10 traces" in report
        assert "Regressions" in report
        assert result.regression_rate == 0.20

    def test_is_safe_to_deploy_below_threshold(self):
        from services.coordination.replay_harness import ReplayResult
        r = ReplayResult(total_traces=100, matched=97, regressions=3)
        assert r.is_safe_to_deploy(max_regression_pct=0.05)

    def test_is_not_safe_to_deploy_above_threshold(self):
        from services.coordination.replay_harness import ReplayResult
        r = ReplayResult(total_traces=100, matched=80, regressions=20)
        assert not r.is_safe_to_deploy(max_regression_pct=0.05)

    def test_unknown_scenario_raises_value_error(self):
        from services.coordination.replay_harness import ReplayHarness
        harness = ReplayHarness()
        with pytest.raises(ValueError, match="Unknown scenario"):
            harness.replay_scenario("nonexistent_scenario_xyz")


# ══════════════════════════════════════════════════════════════════════════════
# P4 — Economic Stability Layer
# ══════════════════════════════════════════════════════════════════════════════

class TestEconomicStabilityLayer:

    def _fresh(self):
        from services.routing.economic_stability import EconomicStabilityLayer
        return EconomicStabilityLayer()

    def test_initial_budget_is_zero(self):
        s = self._fresh()
        assert s.get_hourly_cost_sync("openai") == 0.0

    def test_record_request_increments_budget(self):
        s = self._fresh()
        s.record_request("openai", cost_usd=1.0)
        assert s.get_hourly_cost_sync("openai") == pytest.approx(1.0)

    def test_budget_factor_full_when_under_80pct(self):
        s = self._fresh()
        s.record_request("openai", cost_usd=1.0)   # 20% of $5 budget
        factor = s.get_budget_factor_sync("openai")
        assert factor == pytest.approx(1.0)

    def test_budget_factor_penalised_when_over_budget(self):
        s = self._fresh()
        # Exceed $5 budget
        s.record_request("openai", cost_usd=6.0)
        factor = s.get_budget_factor_sync("openai")
        assert factor < 1.0, "Over-budget providers must have penalty factor < 1.0"

    def test_saturation_factor_1_when_idle(self):
        s = self._fresh()
        assert s.get_saturation_factor_sync("openai") == pytest.approx(1.0)

    def test_saturation_factor_decreases_under_pressure(self):
        """Simulate high request velocity using a tiny-capacity mock provider."""
        from services.routing import economic_stability as es_mod
        # Use a mock provider with tiny capacity so a handful of requests saturates it
        es_mod.PROVIDER_CAPACITIES["mock_sat"] = 0.5   # 0.5 rps capacity
        s = self._fresh()
        now = time.monotonic()
        for _ in range(28):   # 28 reqs / 60s window = 0.47 rps > 0.5 * 0.80 = 0.40 rps → saturated
            s._req_windows.setdefault("mock_sat", []).append(now)
        factor = s.get_saturation_factor_sync("mock_sat")
        del es_mod.PROVIDER_CAPACITIES["mock_sat"]  # cleanup
        assert factor < 1.0, f"Saturated provider must have factor < 1.0, got {factor}"

    def test_ema_cost_initialised_at_baseline(self):
        s = self._fresh()
        ema = s.get_damped_cost_per_1m_sync("openai")
        assert ema == pytest.approx(15.0)

    def test_ema_cost_updates_smoothly(self):
        s = self._fresh()
        # Feed a spike: 100 per 1M
        s.record_request("openai", cost_usd=0.10, tokens_total=1000)
        ema1 = s.get_damped_cost_per_1m_sync("openai")
        # Spike should barely move the EMA (alpha=0.15)
        assert ema1 < 100.0, "EMA must dampen spike"
        assert ema1 > 15.0, "EMA should have moved slightly upward"

    def test_over_budget_flag(self):
        s = self._fresh()
        s.record_request("groq", cost_usd=6.0)
        assert s.is_over_budget_sync("groq") is True

    def test_not_over_budget_when_within_limit(self):
        s = self._fresh()
        s.record_request("groq", cost_usd=1.0)
        assert s.is_over_budget_sync("groq") is False

    def test_combined_stability_factor_range(self):
        s = self._fresh()
        factor = s.get_combined_stability_factor_sync("openai")
        assert 0.0 <= factor <= 1.0

    def test_snapshot_contains_all_providers(self):
        s = self._fresh()
        s.record_request("openai", cost_usd=0.5)
        snap = s.snapshot()
        assert "openai" in snap
        assert "hourly_cost_usd" in snap["openai"]


# ══════════════════════════════════════════════════════════════════════════════
# P5 — Explainability Engine
# ══════════════════════════════════════════════════════════════════════════════

class TestExplainabilityEngine:

    def _make_decision(self, provider="gemini", model="gemini-1.5-pro", tier="mid",
                       cost=0.0005, margin=42.0, lat=800.0, degraded=False,
                       reasons="ADAPTIVE:openai_latency_spike→gemini", policy="default"):
        class _D:
            pass
        d = _D()
        d.request_id = "req_explain_1"
        d.provider = provider
        d.model = model
        d.tier = tier
        d.estimated_cost_usd = cost
        d.projected_margin_pct = margin
        d.predicted_latency_p95_ms = lat
        d.degraded = degraded
        d.routing_reason = reasons
        d.fallback_chain = []
        d.policy = policy
        return d

    def test_explain_returns_explained_decision(self):
        from services.routing.explainability import ExplanationBuilder
        builder = ExplanationBuilder()
        decision = self._make_decision()
        explained = builder.explain(decision, runtime_state="NORMAL")
        assert explained.request_id == "req_explain_1"
        assert "gemini" in explained.summary_line.lower()
        assert len(explained.reasons) >= 1

    def test_humanize_emergency_fallback_reason(self):
        from services.routing.explainability import ExplanationBuilder
        builder = ExplanationBuilder()
        d = self._make_decision(
            provider="groq",
            reasons="EMERGENCY_FB:groq",
            degraded=True,
        )
        explained = builder.explain(d, runtime_state="EMERGENCY")
        assert any("emergency" in r.lower() or "fallback" in r.lower() for r in explained.reasons)

    def test_humanize_coord_frozen_reason(self):
        from services.routing.explainability import ExplanationBuilder
        builder = ExplanationBuilder()
        d = self._make_decision(
            provider="anthropic",
            reasons="COORD_FROZEN:openai | PREFERRED:anthropic",
        )
        explained = builder.explain(d)
        assert any("frozen" in r.lower() for r in explained.reasons)

    def test_cache_reuse_savings_note(self):
        from services.routing.explainability import ExplanationBuilder
        builder = ExplanationBuilder()
        d = self._make_decision(reasons="CACHE:p=0.90 | CACHE_BIAS:groq")
        explained = builder.explain(d)
        assert explained.savings_note is not None
        assert "cache" in explained.savings_note.lower()

    def test_to_dashboard_dict_structure(self):
        from services.routing.explainability import ExplanationBuilder
        builder = ExplanationBuilder()
        explained = builder.explain(self._make_decision())
        d = explained.to_dashboard_dict()
        assert "summary" in d
        assert "decision_reasons" in d
        assert "state" in d

    def test_to_human_text_is_multiline(self):
        from services.routing.explainability import ExplanationBuilder
        builder = ExplanationBuilder()
        explained = builder.explain(self._make_decision())
        text = explained.to_human_text()
        assert "\n" in text
        assert "gemini" in text.lower() or "Gemini" in text

    def test_emergency_state_creates_emergency_summary(self):
        from services.routing.explainability import ExplanationBuilder
        builder = ExplanationBuilder()
        d = self._make_decision(provider="groq", tier="cheap", reasons="EMERGENCY_FB:groq")
        explained = builder.explain(d, runtime_state="EMERGENCY")
        # Summary should call out emergency
        assert "emergency" in explained.summary_line.lower() or "fallback" in explained.summary_line.lower()
