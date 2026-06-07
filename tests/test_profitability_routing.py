import pytest
from unittest.mock import AsyncMock, patch
from services.routing.profitability_engine import RealtimeProfitabilityEngine
from services.routing.dynamic_weighter import DynamicWeighter

@pytest.mark.asyncio
async def test_profitability_engine_local_fallback():
    """Verify profitability engine updates in-memory margins on local fallback."""
    engine = RealtimeProfitabilityEngine(redis_client=None)
    
    # Managed request: cost_usd = 0.05, credits_charged = 100.0 (Rev = 10.0 USD). Margin = 99.5%
    await engine.record_request(
        provider="openai",
        model="gpt-4o",
        cost_usd=0.05,
        credits_charged=100.0,
        byok=False,
        plan="pro",
        cache_hit=False,
        fallback_used=False,
        retry_count=0
    )
    
    margin = engine.get_provider_margin_sync("openai")
    # Margin should start converging from baseline (0.35) towards high margin
    assert margin > 0.35

@pytest.mark.asyncio
async def test_profitability_multiplicative_routing():
    """Verify that low-margin penalizes provider utility to near-zero."""
    engine = RealtimeProfitabilityEngine(redis_client=None)
    
    # Force a very low/unprofitable margin for anthropic locally
    # Cost = 10.0 USD, Revenue = 0.1 USD. Negative margin.
    await engine.record_request(
        provider="anthropic",
        model="claude-3-5-sonnet",
        cost_usd=10.0,
        credits_charged=0.1,
        byok=False,
        plan="pro",
        cache_hit=False,
        fallback_used=False,
        retry_count=0
    )
    
    # Do it multiple times to force convergence below baseline
    for _ in range(5):
         engine._update_local_margin("anthropic", 10.0, 0.1, False)
         
    margin = engine.get_provider_margin_sync("anthropic")
    assert margin < 0.1
    
    # Now check DynamicWeighter utility score computation
    # Mock profitability engine lookup
    with patch("services.routing.profitability_engine.get_profitability_engine", return_value=engine):
        weighter = DynamicWeighter()
        weighted_list = weighter.compute_weights(tier="high")
        
        # Find anthropic and openai in the list
        anthropic_provider = next((w for w in weighted_list if w.provider_id == "anthropic"), None)
        openai_provider = next((w for w in weighted_list if w.provider_id == "openai"), None)
        
        assert anthropic_provider is not None
        assert openai_provider is not None
        assert anthropic_provider.raw_weight < openai_provider.raw_weight
