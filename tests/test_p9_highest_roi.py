"""
tests/test_p9_highest_roi.py
──────────────────────────────
Tests for Prompt Optimization Score, Monthly Savings Forecast, and Runtime Insights.
"""

import pytest
from services.routing.prompt_optimizer import get_prompt_optimizer
from services.routing.savings_tracker import get_savings_tracker

def test_prompt_optimizer_scoring():
    optimizer = get_prompt_optimizer()
    
    # 1. Very short, non-cacheable prompt
    res1 = optimizer.score_prompt("what time is it now?")
    assert res1.verbosity_reduction_score == 50  # Too short
    assert res1.cacheability_score < 100         # "now" is volatile
    assert "now" in "".join(res1.recommendations)
    
    # 2. Routing friendly, highly cacheable prompt
    res2 = optimizer.score_prompt("Extract the names from this list: [Alice, Bob, Charlie]")
    assert res2.routing_friendliness_score > 50  # "extract", "list"
    assert res2.cacheability_score == 100        # No volatiles
    assert res2.overall_score > 70               # Should be a good prompt
    
    # 3. Very long dense prompt
    long_dense = "A" * 5000
    res3 = optimizer.score_prompt(long_dense)
    assert res3.token_efficiency_score < 100     # Density penalty
    assert res3.verbosity_reduction_score < 100  # Length penalty (maybe word count is low, but let's check overall)

def test_savings_tracker_aggregations():
    tracker = get_savings_tracker()
    tracker.reset_for_test()
    
    tracker.record_optimization_savings(1.50)
    tracker.record_cache_savings(0.50)
    tracker.record_escalation_prevention(2.00)
    
    snap = tracker.get_snapshot()
    assert snap.saved_via_optimization_usd == 1.50
    assert snap.avoided_via_cache_reuse_usd == 0.50
    assert snap.avoided_via_escalation_prevention_usd == 2.00
    assert snap.total_savings_usd == 4.00
    
    # Ensure it's additive
    tracker.record_optimization_savings(0.50)
    snap2 = tracker.get_snapshot()
    assert snap2.saved_via_optimization_usd == 2.00
    assert snap2.total_savings_usd == 4.50

@pytest.mark.asyncio
async def test_insights_api_endpoints():
    from routers.runtime_insights import get_monthly_roi, score_prompt, PromptScoreRequest
    
    # Mock Depends / current_user
    current_user = {"id": "test_user"}
    
    # 1. Test get_monthly_roi
    roi_res = await get_monthly_roi(current_user=current_user)
    assert "total_savings_usd" in roi_res
    assert "saved_via_optimization_usd" in roi_res
    
    # 2. Test prompt scoring
    req = PromptScoreRequest(prompt="Summarize this text carefully")
    score_res = await score_prompt(req, current_user=current_user)
    assert "prompt_efficiency_score" in score_res
    assert "breakdown" in score_res
    assert score_res["breakdown"]["routing_friendliness_score"] > 50 # "summarize" keyword
