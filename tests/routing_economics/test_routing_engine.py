"""
tests/routing_economics/test_routing_engine.py
==============================================
Validates the AI economics routing logic, ensuring margin protection,
speculative racing execution, and low-wallet degradation.
"""

import pytest
import asyncio
from services.routing_optimization.routing_engine import RoutingEconomicsEngine, RouteDecision
from services.routing_optimization.provider_scorecard import ProviderScorecard, ProviderMetrics

class MockRedis:
    async def zadd(self, *args, **kwargs): pass
    async def zremrangebyscore(self, *args, **kwargs): pass

@pytest.fixture
def scorecard():
    return ProviderScorecard(MockRedis())

@pytest.fixture
def engine(scorecard):
    return RoutingEconomicsEngine(scorecard)

@pytest.mark.asyncio
async def test_low_wallet_degradation(engine, scorecard):
    """Ensure users with low balances are routed to the cheapest provider to prevent burn."""
    decision = await engine.get_optimal_route(tier="fast", wallet_balance_usd=0.10)
    
    assert decision.primary_provider == "groq"
    assert decision.primary_model == "llama3-8b"
    assert decision.reasoning == "low_wallet_degradation"
    assert decision.estimated_margin_pct >= 90.0

@pytest.mark.asyncio
async def test_speculative_racing_trigger(engine, scorecard):
    """Ensure speculative racing activates for healthy, cheap providers in fast tier."""
    decision = await engine.get_optimal_route(tier="fast", wallet_balance_usd=5.00)
    
    assert decision.is_speculative is True
    assert decision.primary_provider == "groq"
    assert decision.fallback_provider == "openai"
    assert decision.reasoning == "speculative_racing"

@pytest.mark.asyncio
async def test_premium_sla_routing(engine, scorecard):
    """Ensure premium tier prioritizes high-quality models over raw margin."""
    decision = await engine.get_optimal_route(
        tier="premium", 
        wallet_balance_usd=10.00, 
        requires_high_quality=True
    )
    
    assert decision.primary_provider in ["anthropic", "openai"]
    assert "8b" not in decision.primary_model
    assert "haiku" not in decision.primary_model
    assert decision.reasoning == "premium_sla_win"

@pytest.mark.asyncio
async def test_outage_avoidance(engine, scorecard, monkeypatch):
    """Ensure routing bypasses a provider if its SLA error rate is too high."""
    
    async def mock_metrics():
        return {
            "groq": ProviderMetrics(error_rate=0.20), # Groq is down!
            "openai": ProviderMetrics(error_rate=0.0)
        }
        
    monkeypatch.setattr(scorecard, "get_all_metrics", mock_metrics)
    
    decision = await engine.get_optimal_route(tier="fast", wallet_balance_usd=5.00)
    
    # Speculative racing should turn off if Groq is down
    assert decision.is_speculative is False
    assert decision.primary_provider == "openai"
    assert decision.reasoning == "max_margin_stable"

@pytest.mark.asyncio
async def test_speculative_race_execution(engine):
    """Test that the race executor returns the fastest successful result and cancels the loser."""
    
    async def mock_executor(provider, model, payload):
        if provider == "groq":
            await asyncio.sleep(0.05)
            return "groq_won"
        else:
            await asyncio.sleep(0.5)
            return "openai_won"
            
    route = RouteDecision(
        primary_provider="groq",
        primary_model="llama3-8b",
        fallback_provider="openai",
        fallback_model="gpt-4o-mini",
        is_speculative=True
    )
    
    result = await engine.execute_speculative_race(route, {"prompt": "hi"}, mock_executor)
    assert result == "groq_won"
