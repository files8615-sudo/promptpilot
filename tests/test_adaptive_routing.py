import pytest
import os
from unittest.mock import MagicMock, patch
from services.routing.engine import AIRoutingEconomicsEngine, RoutingRequest
from services.routing.provider_registry import get_registry

@pytest.mark.asyncio
async def test_openai_latency_spike_override():
    """Verify that high OpenAI latency routes coding requests to Gemini."""
    registry = get_registry()
    engine = AIRoutingEconomicsEngine()
    
    # 1. Mock high OpenAI latency p95 > 3000ms
    openai_spec = registry.get("openai")
    gemini_spec = registry.get("gemini")
    
    # Ensure providers exist in registry for test
    if not openai_spec:
        class FakeLatency:
            p95_ms = 4000
        class FakeProviderSpec:
            latency = FakeLatency()
            def is_available(self): return True
        registry._providers["openai"] = FakeProviderSpec()
    else:
        openai_spec.latency.p95_ms = 4000
        
    if not gemini_spec:
        class FakeGeminiSpec:
            def is_available(self): return True
        registry._providers["gemini"] = FakeGeminiSpec()
    
    # Request containing code keywords
    req = RoutingRequest(
        request_id="req-code-test",
        user_id="user-123",
        org_id=None,
        plan_code="pro",
        raw_input="def calculate_something(x): return x * 2",
        mode="auto"
    )
    
    # Decide
    decision = engine.decide(req)
    
    assert "ADAPTIVE:openai_latency_spike→gemini" in decision.routing_reason

@pytest.mark.asyncio
async def test_anthropic_error_spike_bypass():
    """Verify that high Anthropic error rate triggers bypass of enterprise safe mode."""
    registry = get_registry()
    engine = AIRoutingEconomicsEngine()
    
    # Reset bypass env variable
    os.environ.pop("BYPASS_ENTERPRISE_SAFE_MODE", None)
    
    anthropic_spec = registry.get("anthropic")
    if not anthropic_spec:
        class FakeReliability:
            success_rate = 0.85
        class FakeAnthropicSpec:
            reliability = FakeReliability()
        registry._providers["anthropic"] = FakeAnthropicSpec()
    else:
        anthropic_spec.reliability.success_rate = 0.85
        
    req = RoutingRequest(
        request_id="req-error-test",
        user_id="user-123",
        org_id=None,
        plan_code="pro",
        raw_input="Hello world",
        mode="auto"
    )
    
    decision = engine.decide(req)
    
    assert os.environ.get("BYPASS_ENTERPRISE_SAFE_MODE") == "1"
    assert "ADAPTIVE:anthropic_error_spike→bypass_safe_mode" in decision.routing_reason

@pytest.mark.asyncio
async def test_cache_hit_affinity_bias():
    """Verify that high cache probability biases selection towards the cheapest tier (e.g. groq)."""
    engine = AIRoutingEconomicsEngine()
    
    req = RoutingRequest(
        request_id="req-cache-bias",
        user_id="user-123",
        org_id=None,
        plan_code="pro",
        raw_input="Hello world",
        mode="auto",
        cache_probability=0.85
    )
    
    decision = engine.decide(req)
    
    assert decision.provider == "groq"
    assert "CACHE_BIAS:groq" in decision.routing_reason
