import pytest
import asyncio
from unittest.mock import AsyncMock, patch, MagicMock
from services.billing_event_bus import BillingEventBus, UsageCompletedEvent, STREAM_BILLING, STREAM_ANALYTICS, STREAM_OBSERVABILITY, STREAM_ASYNC_OPT

@pytest.mark.asyncio
async def test_publish_usage_completed_queue_isolation():
    """Verify that publishing broadcasts to isolated streams correctly."""
    mock_redis = AsyncMock()
    mock_redis.xadd = AsyncMock(return_value="12345")
    
    bus = BillingEventBus(mock_redis)
    
    event = UsageCompletedEvent(
        request_id="req-test",
        user_id="user-123",
        model="gpt-4o-mini",
        provider="openai",
        input_tokens=100,
        output_tokens=50,
        cached_tokens=0,
        estimated_cost_usd="0.001",
        energy_points_used="10.0",
        route_tier="cheap",
        cache_layer_hit=None,
        latency_ms=300,
        reservation_id=None,
        client_request_id=None,
        org_id=9,
        tokens_in=100,
        tokens_out=50,
        cache_hit=False,
        fallback_used=False,
        credits_charged=10.0
    )
    
    # 1. Cheap tier with no cache hit (should NOT publish to async opt stream)
    await bus.publish_usage_completed(event)
    
    # Should call xadd 3 times (billing, analytics, observability)
    assert mock_redis.xadd.call_count == 3
    called_streams = [args[0] for args, kwargs in mock_redis.xadd.call_args_list]
    assert STREAM_BILLING in called_streams
    assert STREAM_ANALYTICS in called_streams
    assert STREAM_OBSERVABILITY in called_streams
    assert STREAM_ASYNC_OPT not in called_streams

    # Reset mock
    mock_redis.xadd.reset_mock()
    
    # 2. High tier (should publish to async opt stream)
    event.route_tier = "high"
    await bus.publish_usage_completed(event)
    
    # Should call xadd 4 times
    assert mock_redis.xadd.call_count == 4
    called_streams = [args[0] for args, kwargs in mock_redis.xadd.call_args_list]
    assert STREAM_ASYNC_OPT in called_streams
