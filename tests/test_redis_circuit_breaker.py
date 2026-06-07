import pytest

from services import circuit_breaker
from services import redis_client_wrapper as rcw
from services.circuit_breaker import CircuitBreaker
from services.redis_client_wrapper import RedisHealth, ResilientRedisWrapper


@pytest.mark.asyncio
async def test_critical_circuit_breaker_denies_when_redis_health_unavailable(monkeypatch):
    wrapper = ResilientRedisWrapper()
    wrapper.health.mark_unavailable()

    class _Redis:
        async def get(self, key):
            return "CLOSED"

    monkeypatch.setattr(rcw, "get_redis_wrapper", lambda: wrapper)
    monkeypatch.setattr(CircuitBreaker, "_get_redis", staticmethod(lambda: _Redis()))

    breaker = CircuitBreaker("openai", model="gpt-test")

    assert wrapper.health.state == RedisHealth.UNAVAILABLE
    assert await breaker._get_state() == "OPEN"
    assert await breaker.can_request() is False


@pytest.mark.asyncio
async def test_critical_circuit_breaker_denies_when_redis_client_missing(monkeypatch):
    wrapper = ResilientRedisWrapper()

    monkeypatch.setattr(rcw, "get_redis_wrapper", lambda: wrapper)
    monkeypatch.setattr(CircuitBreaker, "_get_redis", staticmethod(lambda: None))

    breaker = CircuitBreaker("anthropic", model="claude-test")

    assert await breaker._get_state() == "OPEN"
    assert await breaker.can_request() is False


@pytest.mark.asyncio
async def test_cache_and_analytics_policies_degrade_without_throwing(monkeypatch):
    wrapper = ResilientRedisWrapper()
    wrapper.health.mark_unavailable()

    monkeypatch.setattr(ResilientRedisWrapper, "_get_redis", staticmethod(lambda: None))

    cache_strategy = wrapper.get_fallback_strategy("cache")
    analytics_strategy = wrapper.get_fallback_strategy("analytics")

    assert cache_strategy == {"mode": "offline", "action": "miss"}
    assert analytics_strategy == {"mode": "offline", "action": "degraded"}
    assert wrapper.should_fail_closed("cache") is False
    assert wrapper.should_degrade_noncritical("cache") is True

    result = await wrapper.execute(lambda redis: redis.get("cache:key"), fallback_value=None)
    assert result is None
