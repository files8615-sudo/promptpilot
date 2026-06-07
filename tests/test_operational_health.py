import pytest
from unittest.mock import AsyncMock, MagicMock
from services.ops.operational_health import OperationalHealthScorer

@pytest.fixture
def mock_redis():
    redis = AsyncMock()
    # Default happy path values
    async def get_side_effect(key):
        if key == "cp:heartbeat":
            return b"1"
        if key == "soc:anomalies_last_hour":
            return b"0"
        return None
    redis.get.side_effect = get_side_effect
    return redis

@pytest.mark.asyncio
async def test_perfect_health_score(mock_redis):
    scorer = OperationalHealthScorer(redis_client=mock_redis)
    # Mock error budget summary
    scorer.error_budget.get_summary = AsyncMock(return_value={
        "total_services": 5,
        "healthy": 5,
        "at_risk": 0,
        "critical": 0
    })
    
    score = await scorer.get_score()
    assert score["total_score"] == 100.0
    assert score["grade"] == "A"
    assert score["components"]["slos"]["score"] == 40.0
    assert score["components"]["control_plane"]["score"] == 20.0
    assert score["components"]["dr"]["score"] == 20.0
    assert score["components"]["soc"]["score"] == 20.0

@pytest.mark.asyncio
async def test_degraded_health_score(mock_redis):
    # Missing heartbeat
    async def get_side_effect(key):
        if key == "cp:heartbeat":
            return None
        if key == "soc:anomalies_last_hour":
            return b"15" # > 10 anomalies
        return None
    mock_redis.get.side_effect = get_side_effect
    
    scorer = OperationalHealthScorer(redis_client=mock_redis)
    # Mock error budget summary
    scorer.error_budget.get_summary = AsyncMock(return_value={
        "total_services": 5,
        "healthy": 3,
        "at_risk": 1,
        "critical": 1
    })
    
    score = await scorer.get_score()
    
    # SLO score calculation: 40 - (1*10 + 1*5) = 25
    assert score["components"]["slos"]["score"] == 25.0
    
    # CP score: 0 (missing heartbeat)
    assert score["components"]["control_plane"]["score"] == 0.0
    
    # DR score: 20
    assert score["components"]["dr"]["score"] == 20.0
    
    # SOC score: 10 (>10 anomalies)
    assert score["components"]["soc"]["score"] == 10.0
    
    total = 25.0 + 0.0 + 20.0 + 10.0
    assert score["total_score"] == total
    assert score["grade"] == "F"
