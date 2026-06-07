"""
Unit tests for Cache Quality Tracker, Tenant Economics, and SLO Enforcer state transitions.
"""
import pytest
from services.routing.cache_quality_tracker import get_cache_quality_tracker, CacheQualityTracker
from services.routing.tenant_economics import get_tenant_economics, TenantEconomics
from services.routing.slo_enforcer import get_slo_enforcer, SLOEnforcer
from services.coordination.runtime_state_machine import get_state_machine, RuntimeState

class TestEconomicsAndSLO:
    def test_cache_quality_tracker_clean(self):
        tracker = CacheQualityTracker()
        cache_key = "clean_entry"
        # Purely positive feedback
        tracker.record_feedback(cache_key, accepted=True, retry=False, escalated=False, rejected=False)
        assert tracker.is_cache_entry_reusable_sync(cache_key) is True
        assert tracker.get_quality_score_sync(cache_key) > 0.90

    def test_cache_quality_tracker_penalized(self):
        tracker = CacheQualityTracker()
        cache_key = "bad_entry"
        
        # Negative feedback: retry + rejection + escalation
        tracker.record_feedback(cache_key, accepted=False, retry=True, escalated=True, rejected=True)
        assert tracker.get_quality_score_sync(cache_key) < 0.40
        # Entry should be automatically bypassed
        assert tracker.is_cache_entry_reusable_sync(cache_key) is False

    def test_tenant_economics_spend_limits(self):
        eco = TenantEconomics()
        org_id = "heavy_tenant"
        
        # Org within limits initially
        assert eco.is_org_within_limits_sync(org_id) is True

        # Exceed spend cap (monthly limit: 500.0)
        eco.record_request(org_id, cost_usd=600.0, is_premium=True, is_retry=False)
        assert eco.is_org_within_limits_sync(org_id) is False

    def test_tenant_economics_influence_throttling(self):
        eco = TenantEconomics()
        org_id = "spammy_tenant"
        
        # Initial high influence
        assert eco.get_org_influence_factor_sync(org_id) == 1.0

        # Simulate many requests
        for _ in range(600):
            eco.record_request(org_id, cost_usd=0.001, is_premium=False, is_retry=False)
            
        # Influence should degrade so they can't skew the global metrics
        assert eco.get_org_influence_factor_sync(org_id) < 0.5

    @pytest.mark.asyncio
    async def test_slo_enforcer_nominal(self):
        enforcer = get_slo_enforcer()
        sm = get_state_machine()
        await sm.force_state(RuntimeState.NORMAL)

        # All nominal metrics
        slos = enforcer.evaluate_slos(
            p95_latency_ms=1200.0,
            cache_hit_rate=0.45,
            retry_storm_rate=0.01,
            margin_floor=0.45,
            provider_saturation=0.20,
            premium_escalation=0.05,
            replay_regression=0.01
        )
        # Verify no violations
        assert all(not r.violated for r in slos.values())

        state = await enforcer.enforce_runtime_state(slos)
        assert state == RuntimeState.NORMAL

    @pytest.mark.asyncio
    async def test_slo_enforcer_latency_violation(self):
        enforcer = get_slo_enforcer()
        sm = get_state_machine()
        await sm.force_state(RuntimeState.NORMAL)

        # Violated p95 latency SLO (> 4000ms)
        slos = enforcer.evaluate_slos(
            p95_latency_ms=4500.0,
            cache_hit_rate=0.45,
            retry_storm_rate=0.01,
            margin_floor=0.45,
            provider_saturation=0.20,
            premium_escalation=0.05,
            replay_regression=0.01
        )
        assert slos["p95_latency_ms"].violated

        # Transition should trigger DEGRADED / PRESSURED state
        state = await enforcer.enforce_runtime_state(slos)
        assert state in (RuntimeState.DEGRADED, RuntimeState.PRESSURED)
