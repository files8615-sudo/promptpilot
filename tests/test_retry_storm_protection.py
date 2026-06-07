import pytest
import asyncio
from unittest.mock import AsyncMock, patch
from services.model_gateway import ModelGateway, ModelGatewayRequest, ModelGatewayError, ModelGatewayExhaustedError
from services.redis_client_wrapper import get_redis_wrapper

@pytest.mark.asyncio
async def test_retry_caps_and_cross_provider_limit(monkeypatch):
    # Mock Redis to trigger local fallback
    wrapper = get_redis_wrapper()
    wrapper.health.mark_unavailable()
    
    gateway = ModelGateway()
    
    # Mock DPA whitelist check to always allow
    monkeypatch.setattr("services.compliance_engine.SubprocessorWhitelist.check_provider", lambda s, p: True)
    
    # Mock circuit breaker and health tracker to always allow requests
    monkeypatch.setattr("services.circuit_breaker.CircuitBreaker.can_request", AsyncMock(return_value=True))
    monkeypatch.setattr("services.provider_health.ProviderHealthTracker.is_degraded", AsyncMock(return_value=False))
    
    # Mock _call_single to fail to trigger retries and fallback
    mock_call_single = AsyncMock(side_effect=ModelGatewayError("Temporary LLM error", retryable=True))
    monkeypatch.setattr(gateway, "_call_single", mock_call_single)
    
    req = ModelGatewayRequest(
        messages=[{"role": "user", "content": "hello"}],
        model="gpt-test",
        provider="openai",
        max_retries=5, # Requested max_retries is 5
        fallback_providers=["anthropic", "gemini", "groq"],
        api_keys={"openai": "mock-key", "anthropic": "mock-key", "gemini": "mock-key", "groq": "mock-key"}
    )
    
    with pytest.raises(ModelGatewayExhaustedError) as exc_info:
        await gateway.call(req)
        
    # Verify that:
    # 1. Total attempts across all providers is capped at 3 (cross-provider limit)
    # 2. Although max_retries=5, it did not execute 5 retries on the first provider (cap is 2 retries, meaning max 3 attempts on the first provider)
    # Since total attempts is capped at 3, the total calls to _call_single should be exactly 3.
    assert mock_call_single.call_count == 3

@pytest.mark.asyncio
async def test_rolling_failure_budget_disables_retries(monkeypatch):
    wrapper = get_redis_wrapper()
    wrapper.health.mark_unavailable()
    
    gateway = ModelGateway()
    monkeypatch.setattr("services.compliance_engine.SubprocessorWhitelist.check_provider", lambda s, p: True)
    monkeypatch.setattr("services.circuit_breaker.CircuitBreaker.can_request", AsyncMock(return_value=True))
    monkeypatch.setattr("services.provider_health.ProviderHealthTracker.is_degraded", AsyncMock(return_value=False))
    
    # Pre-populate failure outcomes in local rolling history to exceed 10% failure budget
    # We need at least 10 outcomes to evaluate the budget. Let's record 10 failures.
    gateway._local_outcomes = [0] * 10
    
    mock_call_single = AsyncMock(side_effect=ModelGatewayError("Temporary LLM error", retryable=True))
    monkeypatch.setattr(gateway, "_call_single", mock_call_single)
    
    req = ModelGatewayRequest(
        messages=[{"role": "user", "content": "hello"}],
        model="gpt-test",
        provider="openai",
        max_retries=3,
        fallback_providers=["openai"],
        api_keys={"openai": "mock-key"}
    )
    
    with pytest.raises(ModelGatewayExhaustedError):
        await gateway.call(req)
        
    # Since the failure budget is exceeded (>10% failures in rolling window), retries should be disabled immediately.
    # So only 1 attempt (the initial one) should be made, and no retries.
    assert mock_call_single.call_count == 1

@pytest.mark.asyncio
async def test_global_request_ceiling(monkeypatch):
    wrapper = get_redis_wrapper()
    wrapper.health.mark_unavailable()
    
    gateway = ModelGateway()
    monkeypatch.setattr("services.compliance_engine.SubprocessorWhitelist.check_provider", lambda s, p: True)
    
    # Configure global request ceiling of 5 for this test
    monkeypatch.setenv("GLOBAL_REQUEST_CEILING", "5")
    
    # Set current active concurrent requests in local tracker to 5
    gateway._local_concurrent = 5
    
    req = ModelGatewayRequest(
        messages=[{"role": "user", "content": "hello"}],
        model="gpt-test",
        provider="openai"
    )
    
    with pytest.raises(ModelGatewayError) as exc_info:
        await gateway.call(req)
        
    assert "Global request ceiling exceeded" in str(exc_info.value)
    
    # Clean up local concurrent tracker
    gateway._local_concurrent = 0
