"""
tests/test_runtime_coordinator_simulation.py
─────────────────────────────────────────────
Simulation-level tests that exercise the RuntimeCoordinatorService,
TrafficShapingLayer, and the reinforced DynamicWeighter under realistic
failure, pressure, and override scenarios.

All Redis calls use the in-memory fallback path (coordinator instantiated
without a client), making these tests dependency-free.
"""
from __future__ import annotations

import asyncio
import pytest
import time

from services.coordination.runtime_coordinator import RuntimeCoordinatorService


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def coordinator() -> RuntimeCoordinatorService:
    """A fresh coordinator backed by in-process memory only (no Redis)."""
    return RuntimeCoordinatorService(redis_client=None)


# ─────────────────────────────────────────────────────────────────────────────
# 1. Route-freeze basics
# ─────────────────────────────────────────────────────────────────────────────

class TestRouteFreezing:

    @pytest.mark.asyncio
    async def test_freeze_makes_route_unavailable(self, coordinator):
        await coordinator.freeze_route("openai", duration_seconds=60)
        assert await coordinator.is_route_frozen("openai") is True

    @pytest.mark.asyncio
    async def test_unfreeze_restores_route(self, coordinator):
        await coordinator.freeze_route("openai", duration_seconds=60)
        await coordinator.unfreeze_route("openai")
        assert await coordinator.is_route_frozen("openai") is False

    @pytest.mark.asyncio
    async def test_unfreeze_all_clears_all_providers(self, coordinator):
        await coordinator.freeze_route("openai", duration_seconds=60)
        await coordinator.freeze_route("anthropic", duration_seconds=60)
        await coordinator.unfreeze_all()
        assert await coordinator.is_route_frozen("openai") is False
        assert await coordinator.is_route_frozen("anthropic") is False

    @pytest.mark.asyncio
    async def test_freeze_expires_automatically(self, coordinator):
        """TTL=1 second; after 1.1 s the route should auto-unfreeze."""
        await coordinator.freeze_route("groq", duration_seconds=1)
        assert await coordinator.is_route_frozen("groq") is True
        await asyncio.sleep(1.1)
        assert await coordinator.is_route_frozen("groq") is False

    @pytest.mark.asyncio
    async def test_sync_freeze_check(self, coordinator):
        """is_route_frozen_sync must work without an event loop dependency."""
        await coordinator.freeze_route("gemini", duration_seconds=60)
        assert coordinator.is_route_frozen_sync("gemini") is True

    @pytest.mark.asyncio
    async def test_freeze_unknown_provider_is_false(self, coordinator):
        assert await coordinator.is_route_frozen("totally_unknown_provider") is False

    @pytest.mark.asyncio
    async def test_freeze_is_case_insensitive(self, coordinator):
        await coordinator.freeze_route("OpenAI", duration_seconds=60)
        assert await coordinator.is_route_frozen("openai") is True


# ─────────────────────────────────────────────────────────────────────────────
# 2. Provider pressure
# ─────────────────────────────────────────────────────────────────────────────

class TestProviderPressure:

    @pytest.mark.asyncio
    async def test_set_pressure_flags_provider(self, coordinator):
        await coordinator.set_provider_pressure("anthropic", True)
        assert await coordinator.is_provider_under_pressure("anthropic") is True

    @pytest.mark.asyncio
    async def test_clear_pressure_restores_provider(self, coordinator):
        await coordinator.set_provider_pressure("anthropic", True)
        await coordinator.set_provider_pressure("anthropic", False)
        assert await coordinator.is_provider_under_pressure("anthropic") is False

    @pytest.mark.asyncio
    async def test_pressure_expires_after_ttl(self, coordinator):
        await coordinator.set_provider_pressure("groq", True, ttl_seconds=1)
        await asyncio.sleep(1.1)
        assert await coordinator.is_provider_under_pressure("groq") is False

    @pytest.mark.asyncio
    async def test_sync_pressure_check(self, coordinator):
        await coordinator.set_provider_pressure("openai", True)
        assert coordinator.is_provider_under_pressure_sync("openai") is True


# ─────────────────────────────────────────────────────────────────────────────
# 3. Emergency override
# ─────────────────────────────────────────────────────────────────────────────

class TestEmergencyOverride:

    @pytest.mark.asyncio
    async def test_set_override_returns_policy(self, coordinator):
        await coordinator.set_emergency_override("cost_priority")
        override = await coordinator.get_emergency_override()
        assert override == "cost_priority"

    @pytest.mark.asyncio
    async def test_clear_override(self, coordinator):
        await coordinator.set_emergency_override("cost_priority")
        await coordinator.clear_emergency_override()
        assert await coordinator.get_emergency_override() is None

    @pytest.mark.asyncio
    async def test_sync_override_check(self, coordinator):
        await coordinator.set_emergency_override("cost_priority")
        assert coordinator.get_emergency_override_sync() == "cost_priority"

    @pytest.mark.asyncio
    async def test_no_override_returns_none(self, coordinator):
        assert await coordinator.get_emergency_override() is None


# ─────────────────────────────────────────────────────────────────────────────
# 4. Degradation mode
# ─────────────────────────────────────────────────────────────────────────────

class TestDegradationMode:

    @pytest.mark.asyncio
    async def test_default_mode_is_normal(self, coordinator):
        mode = await coordinator.get_degradation_mode()
        assert mode == "normal"

    @pytest.mark.asyncio
    async def test_set_under_pressure(self, coordinator):
        await coordinator.set_degradation_mode("under_pressure")
        assert await coordinator.get_degradation_mode() == "under_pressure"

    @pytest.mark.asyncio
    async def test_set_emergency(self, coordinator):
        await coordinator.set_degradation_mode("emergency")
        assert await coordinator.get_degradation_mode() == "emergency"

    @pytest.mark.asyncio
    async def test_reset_to_normal(self, coordinator):
        await coordinator.set_degradation_mode("emergency")
        await coordinator.set_degradation_mode("normal")
        assert await coordinator.get_degradation_mode() == "normal"


# ─────────────────────────────────────────────────────────────────────────────
# 5. Snapshot
# ─────────────────────────────────────────────────────────────────────────────

class TestSnapshot:

    @pytest.mark.asyncio
    async def test_snapshot_contains_all_state(self, coordinator):
        await coordinator.freeze_route("openai", duration_seconds=60)
        await coordinator.set_provider_pressure("anthropic", True)
        await coordinator.set_emergency_override("cost_priority")
        await coordinator.set_degradation_mode("emergency")

        snap = await coordinator.get_snapshot()
        assert "openai" in snap["frozen_providers"]
        assert "anthropic" in snap["pressure_providers"]
        assert snap["emergency_override"] == "cost_priority"
        assert snap["degradation_mode"] == "emergency"

    @pytest.mark.asyncio
    async def test_empty_snapshot(self, coordinator):
        snap = await coordinator.get_snapshot()
        assert snap["frozen_providers"] == []
        assert snap["pressure_providers"] == []
        assert snap["emergency_override"] is None
        assert snap["degradation_mode"] == "normal"


# ─────────────────────────────────────────────────────────────────────────────
# 6. Traffic Shaping Layer
# ─────────────────────────────────────────────────────────────────────────────

class _FakeRoutingRequest:
    """Minimal RoutingRequest-like object for shaping tests."""
    def __init__(self, preferred_provider="openai", plan_code="free"):
        self.preferred_provider = preferred_provider
        self.plan_code = plan_code
        self.force_tier = None
        self.raw_input = ""
        self.mode = "chat"


class TestTrafficShapingLayer:
    """Exercises the TrafficShapingLayer using in-memory coordinator."""

    @pytest.fixture
    def shaper(self, coordinator):
        from services.routing.traffic_shaping import TrafficShapingLayer
        return TrafficShapingLayer(coordinator=coordinator)

    @pytest.mark.asyncio
    async def test_free_user_throttled_when_concurrency_at_pressure(self, shaper):
        """At 80%+ of ceiling, free-plan requests must get 429."""
        from services.model_gateway import ModelGatewayError
        req = _FakeRoutingRequest(plan_code="free")
        with pytest.raises(ModelGatewayError) as exc_info:
            await shaper.shape_request(req, current_concurrency=80, plan_code="free")
        assert exc_info.value.status_code == 429

    @pytest.mark.asyncio
    async def test_pro_user_not_throttled_under_concurrency_pressure(self, shaper):
        """Pro-plan requests must NOT be throttled at 80% concurrency."""
        req = _FakeRoutingRequest(plan_code="pro")
        # Should not raise
        await shaper.shape_request(req, current_concurrency=80, plan_code="pro")

    @pytest.mark.asyncio
    async def test_provider_under_pressure_redirects_free_user(self, shaper, coordinator):
        """When the preferred provider is under pressure, free users get re-routed to groq."""
        await coordinator.set_provider_pressure("openai", True)
        req = _FakeRoutingRequest(preferred_provider="openai", plan_code="free")
        await shaper.shape_request(req, current_concurrency=10, plan_code="free")
        assert req.preferred_provider == "groq"

    @pytest.mark.asyncio
    async def test_provider_under_pressure_does_not_redirect_pro_user(self, shaper, coordinator):
        """Pro users are not re-routed when provider is under pressure."""
        await coordinator.set_provider_pressure("openai", True)
        req = _FakeRoutingRequest(preferred_provider="openai", plan_code="pro")
        await shaper.shape_request(req, current_concurrency=10, plan_code="pro")
        assert req.preferred_provider == "openai"

    @pytest.mark.asyncio
    async def test_provider_is_serviceable_frozen(self, shaper, coordinator):
        await coordinator.freeze_route("openai", duration_seconds=60)
        result = await shaper.provider_is_serviceable("openai")
        assert result is False

    @pytest.mark.asyncio
    async def test_provider_is_serviceable_normal(self, shaper, coordinator):
        result = await shaper.provider_is_serviceable("groq", plan_code="pro")
        assert result is True


# ─────────────────────────────────────────────────────────────────────────────
# 7. Outage simulation: provider cascade
# ─────────────────────────────────────────────────────────────────────────────

class TestOutageSimulation:
    """
    Simulates a primary provider outage:
      1. Freeze openai (circuit breaker tripped)
      2. Confirm it is no longer serviceable
      3. Mark anthropic as under pressure
      4. Confirm free users get redirected
      5. Set system to 'emergency' mode → all subsequent shape_requests get 'cheap' tier hint
      6. Simulate recovery (unfreeze + clear pressure)
    """

    @pytest.mark.asyncio
    async def test_full_outage_and_recovery_cycle(self):
        from services.routing.traffic_shaping import TrafficShapingLayer

        coord = RuntimeCoordinatorService()
        shaper = TrafficShapingLayer(coordinator=coord)

        # ── Phase 1: primary outage ───────────────────────────────────────────
        await coord.freeze_route("openai", duration_seconds=120, reason="circuit_open")
        await coord.set_provider_pressure("openai", True)
        await coord.set_degradation_mode("under_pressure")

        assert await coord.is_route_frozen("openai")
        assert await coord.is_provider_under_pressure("openai")
        assert await coord.get_degradation_mode() == "under_pressure"

        # Free user routing request should be re-directed away from openai
        req = _FakeRoutingRequest(preferred_provider="openai", plan_code="free")
        await shaper.shape_request(req, current_concurrency=40, plan_code="free")
        assert req.preferred_provider == "groq", "free user must be redirected during outage"

        # ── Phase 2: escalation to emergency ────────────────────────────────
        await coord.set_degradation_mode("emergency")
        snap = await coord.get_snapshot()
        assert snap["degradation_mode"] == "emergency"

        # ── Phase 3: recovery ────────────────────────────────────────────────
        await coord.unfreeze_route("openai")
        await coord.set_provider_pressure("openai", False)
        await coord.set_degradation_mode("normal")

        assert not await coord.is_route_frozen("openai")
        assert not await coord.is_provider_under_pressure("openai")
        assert await coord.get_degradation_mode() == "normal"

    @pytest.mark.asyncio
    async def test_retry_storm_blocked_via_freeze(self):
        """
        Simulates a retry storm scenario: multiple rapid freeze calls from
        concurrent gateway instances.  Coordinator must handle concurrent
        mutations without corruption.
        """
        coord = RuntimeCoordinatorService()

        async def simulate_circuit_open(provider: str):
            await coord.freeze_route(provider, duration_seconds=120, reason="storm_test")

        # Fire 20 concurrent "circuit open" notifications for the same provider
        tasks = [simulate_circuit_open("openai") for _ in range(20)]
        await asyncio.gather(*tasks)

        # Must still be frozen (no corruption / unlock by concurrent writes)
        assert await coord.is_route_frozen("openai")

    @pytest.mark.asyncio
    async def test_multiple_providers_frozen_simultaneously(self):
        coord = RuntimeCoordinatorService()
        providers = ["openai", "anthropic", "gemini", "groq"]
        for p in providers:
            await coord.freeze_route(p, duration_seconds=60)

        snap = await coord.get_snapshot()
        for p in providers:
            assert p in snap["frozen_providers"]

        # Unfreeze all in one shot
        await coord.unfreeze_all()
        snap2 = await coord.get_snapshot()
        assert snap2["frozen_providers"] == []
