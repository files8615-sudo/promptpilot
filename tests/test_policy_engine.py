import pytest
from unittest.mock import MagicMock, patch
from services.routing.policy_config import get_policy_engine, RuntimePolicyEngine, RuntimePolicy
from services.routing.engine import AIRoutingEconomicsEngine, RoutingRequest
from services.routing.provider_registry import ProviderSpec, get_registry
from services.routing.dynamic_weighter import get_weighter
from decimal import Decimal

def test_policy_resolution():
    engine = get_policy_engine()
    assert engine.resolve_policy_name("enterprise") == "enterprise_safe"
    assert engine.resolve_policy_name("team") == "enterprise_safe"
    assert engine.resolve_policy_name("free") == "cost_priority"
    assert engine.resolve_policy_name("pro") == "default"

def test_policy_blocking_rules(monkeypatch):
    # Mock compliance whitelist to return True for openai and False for groq
    monkeypatch.setattr("services.routing.policy_config.SubprocessorWhitelist.check_provider", lambda s, p: p == "openai")
    
    # Mock a ProviderSpec for Groq and OpenAI using MagicMock
    openai_spec = MagicMock()
    openai_spec.provider_id = "openai"
    openai_spec.reliability.success_rate = 0.96
    openai_spec.latency.p95_ms = 1500.0
    
    groq_spec = MagicMock()
    groq_spec.provider_id = "groq"
    groq_spec.reliability.success_rate = 0.96
    groq_spec.latency.p95_ms = 1500.0
    
    policy = get_policy_engine().get_policy("enterprise_safe")
    
    # OpenAI is compliant -> not blocked
    assert policy.is_provider_blocked(openai_spec) is False
    # Groq is not compliant -> blocked
    assert policy.is_provider_blocked(groq_spec) is True

def test_engine_decide_respects_policy_blocking(monkeypatch):
    # Mock compliance whitelist to return True for openai and False for groq
    monkeypatch.setattr("services.routing.policy_config.SubprocessorWhitelist.check_provider", lambda s, p: p == "openai")
    
    # Mock classification to return a high complexity
    monkeypatch.setattr("services.model_router.ModelRouter.classify_complexity", lambda s, r, m: 0.9)
    
    # Create an request on the enterprise plan (resolves to enterprise_safe policy, which blocks non-compliant Groq)
    # We force high tier where OpenAI has registered models.
    req = RoutingRequest(
        request_id="test-policy-req",
        user_id="user-1",
        org_id=None,
        plan_code="enterprise",
        raw_input="Hello world",
        wallet_balance=Decimal("100"),
        force_tier="high"
    )
    
    engine = AIRoutingEconomicsEngine()
    decision = engine.decide(req)
    
    # The active policy is enterprise_safe (since plan_code="enterprise")
    assert decision.policy == "enterprise_safe"
    
    # Since Groq is blocked, the selected provider should NOT be groq
    assert decision.provider != "groq"
    
    # Fallback chain should also filter out groq
    for fb in decision.fallback_chain:
        assert fb["provider"] != "groq"
