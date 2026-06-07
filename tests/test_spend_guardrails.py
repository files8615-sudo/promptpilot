import pytest
from unittest.mock import AsyncMock, patch

from services.cost_intelligence.provider_spend_caps import ProviderSpendCaps

@pytest.fixture
def mock_redis():
    mock = AsyncMock()
    return mock

@pytest.fixture
def caps():
    return ProviderSpendCaps()

@pytest.mark.asyncio
@patch("services.cost_intelligence.provider_spend_caps._get_redis")
async def test_check_provider_normal(mock_get_redis, mock_redis, caps):
    mock_get_redis.return_value = mock_redis
    
    # Mock not frozen
    mock_redis.get.side_effect = [None, b"100000000"]  # Not frozen, spent 100 USD
    
    with patch("services.cost_intelligence.provider_spend_caps._get_cap", return_value=500.0):
        result = await caps.check_provider("openai")
        
        assert result["allowed"] is True
        assert result["state"] == "normal"
        assert result["spent_usd"] == 100.0

@pytest.mark.asyncio
@patch("services.cost_intelligence.provider_spend_caps._get_redis")
async def test_check_provider_warning(mock_get_redis, mock_redis, caps):
    mock_get_redis.return_value = mock_redis
    
    # Mock not frozen, but near limit
    mock_redis.get.side_effect = [None, b"450000000"]  # Spent 450 USD
    
    with patch("services.cost_intelligence.provider_spend_caps._get_cap", return_value=500.0):
        result = await caps.check_provider("openai")
        
        assert result["allowed"] is True
        assert result["state"] == "warning"

@pytest.mark.asyncio
@patch("services.cost_intelligence.provider_spend_caps._get_redis")
async def test_check_provider_breach(mock_get_redis, mock_redis, caps):
    mock_get_redis.return_value = mock_redis
    
    # Mock not frozen, but over limit
    mock_redis.get.side_effect = [None, b"600000000"]  # Spent 600 USD
    
    with patch("services.cost_intelligence.provider_spend_caps._get_cap", return_value=500.0):
        result = await caps.check_provider("openai")
        
        assert result["allowed"] is False
        assert result["state"] == "frozen"
        # Should call freeze (set freeze key)
        mock_redis.set.assert_called_once()

@pytest.mark.asyncio
@patch("services.cost_intelligence.provider_spend_caps._get_redis")
async def test_check_provider_already_frozen(mock_get_redis, mock_redis, caps):
    mock_get_redis.return_value = mock_redis
    
    # Mock frozen
    mock_redis.get.side_effect = [b"1", b"200000000"]  # Frozen=True, spent 200 USD
    
    with patch("services.cost_intelligence.provider_spend_caps._get_cap", return_value=500.0):
        result = await caps.check_provider("openai")
        
        assert result["allowed"] is False
        assert result["state"] == "frozen"

@pytest.mark.asyncio
@patch("services.cost_intelligence.provider_spend_caps._get_redis")
async def test_get_all_provider_status(mock_get_redis, mock_redis, caps):
    mock_get_redis.return_value = mock_redis
    
    # Just mock everything as safe
    mock_redis.get.return_value = b"0"
    
    result = await caps.get_all_provider_status()
    assert "providers" in result
    assert "openai" in result["providers"]
    assert "anthropic" in result["providers"]
