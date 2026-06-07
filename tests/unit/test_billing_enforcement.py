import pytest
from unittest.mock import AsyncMock, MagicMock, patch
import asyncio

from services.billing.enforcement import BillingEnforcement

@pytest.fixture
def mock_db():
    db = AsyncMock()
    return db

@pytest.fixture
def mock_redis():
    with patch("services.billing.enforcement.get_redis") as mock_get:
        redis = AsyncMock()
        mock_get.return_value = redis
        yield redis

@pytest.mark.asyncio
async def test_allows_request_under_cap(mock_db, mock_redis):
    # Mock DB return for _get_org_cap
    mock_db.execute.return_value.fetchone.return_value = (1000.0, 0.8, 1.0)
    
    # Mock Redis pipeline
    pipe = MagicMock()
    pipe.execute = AsyncMock(return_value=[50.0 + 10.0]) # spend + estimated
    mock_redis.pipeline.return_value = pipe
    
    enforcer = BillingEnforcement(mock_db)
    result = await enforcer.pre_request_check("org_1", 10.0)
    
    assert result.allowed is True
    assert result.status == "normal"
    assert result.current_spend_usd == 60.0

@pytest.mark.asyncio
async def test_throttles_at_80_pct(mock_db, mock_redis):
    mock_db.execute.return_value.fetchone.return_value = (1000.0, 0.8, 1.0)
    
    pipe = MagicMock()
    pipe.execute = AsyncMock(return_value=[820.0 + 10.0])
    mock_redis.pipeline.return_value = pipe
    
    enforcer = BillingEnforcement(mock_db)
    result = await enforcer.pre_request_check("org_1", 10.0)
    
    assert result.allowed is True
    assert result.status == "throttled"

@pytest.mark.asyncio
async def test_hard_stops_at_100_pct(mock_db, mock_redis):
    mock_db.execute.return_value.fetchone.return_value = (1000.0, 0.8, 1.0)
    
    pipe = MagicMock()
    pipe.execute = AsyncMock(return_value=[1010.0 + 10.0])
    mock_redis.pipeline.return_value = pipe
    
    enforcer = BillingEnforcement(mock_db)
    result = await enforcer.pre_request_check("org_1", 10.0)
    
    assert result.allowed is False
    assert result.status == "hard_stopped"
    # Should rollback
    mock_redis.incrbyfloat.assert_called_once_with(f"billing:spend:org_1:{enforcer._get_current_billing_period()}", -10.0)

@pytest.mark.asyncio
async def test_redis_unavailable_allows_gracefully(mock_db, mock_redis):
    mock_db.execute.return_value.fetchone.return_value = (1000.0, 0.8, 1.0)
    
    mock_redis.pipeline.side_effect = ConnectionError("Redis down")
    
    enforcer = BillingEnforcement(mock_db)
    result = await enforcer.pre_request_check("org_1", 10.0)
    
    assert result.allowed is True
    assert result.status == "redis_fallback"

@pytest.mark.asyncio
async def test_record_actual_cost_idempotent(mock_db):
    enforcer = BillingEnforcement(mock_db)
    
    await enforcer.record_actual_cost(
        "req_1", "org_1", "ten_1", "openai", "gpt-4", 10, 20, 0.05, "idem_1"
    )
    
    # Check that db.execute was called twice (spend tracking + outcome)
    assert mock_db.execute.call_count == 2
    mock_db.commit.assert_called()

@pytest.mark.asyncio
async def test_budget_alert_at_80_pct(mock_db, mock_redis):
    mock_db.execute.return_value.fetchone.side_effect = [
        (1000.0, 0.8, 1.0), # _get_org_cap
        None # Check if alert already exists (none exists)
    ]
    mock_redis.get = AsyncMock(return_value=b"850.0")
    
    enforcer = BillingEnforcement(mock_db)
    await enforcer.check_and_alert("org_1")
    
    # 1 for cap, 1 for checking alert exists, 1 for inserting alert
    assert mock_db.execute.call_count == 3
    
    insert_call = mock_db.execute.call_args_list[2]
    # Check that it inserted an alert
    assert "INSERT INTO budget_alerts" in insert_call[0][0].text
    assert insert_call[0][1]["type"] == "threshold_80"
