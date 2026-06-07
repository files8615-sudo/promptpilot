import pytest
import time
import asyncio
from unittest.mock import AsyncMock, patch
from services.circuit_breaker import CircuitBreaker
from services.provider_health import ProviderHealthTracker
from services.redis_client_wrapper import get_redis_wrapper, RedisHealth

@pytest.mark.asyncio
async def test_circuit_breaker_consecutive_successes_requirement(monkeypatch):
    # Mock Redis wrapper to be unavailable to trigger local memory fallback
    wrapper = get_redis_wrapper()
    wrapper.health.mark_unavailable()
    monkeypatch.setattr(CircuitBreaker, "_get_redis", staticmethod(lambda: None))
    
    # We will test in local/test mode where the circuit breaker falls back to local memory
    monkeypatch.setenv("TEST_MODE", "true")
    
    breaker = CircuitBreaker("test-provider", model="test-model", consecutive_success_threshold=5, recovery_timeout=1)
    
    # Trigger state transition to OPEN by recording failure in HALF_OPEN
    breaker._local_state = "HALF_OPEN"
    await breaker.record_failure()
    assert await breaker._get_state() == "OPEN"
    
    # Simulate recovery timeout to move to HALF_OPEN
    breaker._local_opened_at = time.time() - 2.0
    assert await breaker.can_request() is True
    assert breaker._local_state == "HALF_OPEN"
    
    # Test that consecutive successes must reach threshold (5) to close circuit
    for i in range(1, 5):
        await breaker.record_success()
        assert breaker._local_state == "HALF_OPEN", f"Circuit closed prematurely at {i} successes"
        
    # 5th success closes the circuit
    await breaker.record_success()
    assert breaker._local_state == "CLOSED"

@pytest.mark.asyncio
async def test_provider_health_tracker_route_stability_and_quarantine(monkeypatch):
    # Mock Redis wrapper to be unavailable
    wrapper = get_redis_wrapper()
    wrapper.health.mark_unavailable()
    monkeypatch.setattr(ProviderHealthTracker, "_get_keys", lambda s, p, m: ("", "", "", ""))
    
    tracker = ProviderHealthTracker(window_size=10, error_threshold=0.3, degrade_ttl=2)
    provider = "test-stabil-prov"
    model = "test-model"
    key = f"{provider}:{model}"
    
    # Initially healthy
    assert await tracker.is_degraded(provider, model) is False
    
    # Record failures to trigger degradation
    # We need >= 5 attempts to evaluate health
    for _ in range(5):
        await tracker.record_attempt(provider, model, success=False, latency_ms=100)
        
    # Should transition to degraded and record transition timestamp
    assert await tracker.is_degraded(provider, model) is True
    first_transition = tracker._local_last_transition.get(key, 0.0)
    assert first_transition > 0.0
    
    # Minimum route stability check: try to change back/forth or trigger degradation again
    # Recording success should not immediately remove degradation until TTL (2s) expires
    await tracker.record_attempt(provider, model, success=True, latency_ms=100)
    assert await tracker.is_degraded(provider, model) is True
    
    # Wait for TTL to expire
    await asyncio.sleep(2.1)
    
    # Accessing is_degraded should end quarantine and record new transition timestamp
    assert await tracker.is_degraded(provider, model) is False
    second_transition = tracker._local_last_transition.get(key, 0.0)
    assert second_transition > first_transition
    
    # Attempting to degrade again immediately within 30s stability window should be skipped
    # Record failures
    for _ in range(5):
        await tracker.record_attempt(provider, model, success=False, latency_ms=100)
    
    # Degradation should NOT trigger due to the 30s stability window restriction
    assert await tracker.is_degraded(provider, model) is False
