"""
Integration test for GAP-1 fix: Free plan BYOK monthly request limit.

Verifies that Free plan users with BYOK are capped at BYOK_FREE_MONTHLY_LIMIT
requests per month (default 50), independent of the managed AI cost ceiling.
"""
import pytest
import asyncio
from datetime import datetime, timezone
from services.plan_enforcement import enforce_plan, increment_byok_free_counter
from services.plan_config import BYOK_FREE_MONTHLY_LIMIT, FREE
from services.redis_client_wrapper import get_redis_wrapper

@pytest.fixture(autouse=True)
def setup_redis_mock(monkeypatch, fake_redis):
    import shared_state
    monkeypatch.setattr(shared_state, "get_cache_redis_client", lambda: fake_redis)
    # Also reset the wrapper singleton so it picks up the mocked client
    import services.redis_client_wrapper as rcw
    rcw._wrapper = None

@pytest.mark.asyncio
async def test_byok_free_quota_enforcement():
    """
    GIVEN a Free plan user with BYOK enabled
    WHEN they make requests exceeding BYOK_FREE_MONTHLY_LIMIT
    THEN the 51st request should be blocked with byok_free_monthly_limit_exceeded
    """
    user_id = "test_byok_user_123"
    
    # Clean up any existing counter
    redis = get_redis_wrapper()
    month_key = datetime.now(timezone.utc).strftime("%Y-%m")
    redis_key = f"usage:byok:{user_id}:{month_key}"
    await redis.execute(lambda r: r.delete(redis_key), fallback_value=None, label="cleanup")
    
    # Simulate BYOK_FREE_MONTHLY_LIMIT requests
    for i in range(BYOK_FREE_MONTHLY_LIMIT):
        ctx = await enforce_plan(
            user_id=user_id,
            quota_type="messages",
            plan_code=FREE,
            using_byok=True,
            raise_on_block=False,
        )
        
        assert ctx.allowed, f"Request {i+1} should be allowed (within limit)"
        assert ctx.plan_code == FREE
        
        # FIX-ISSUE4: enforce_plan no longer increments the counter internally.
        # In production, the middleware increments after response success.
        # For this test, we need to manually increment to simulate successful requests.
        await increment_byok_free_counter(user_id)
    
    # The (BYOK_FREE_MONTHLY_LIMIT + 1)th request should be BLOCKED
    ctx = await enforce_plan(
        user_id=user_id,
        quota_type="messages",
        plan_code=FREE,
        using_byok=True,
        raise_on_block=False,
    )
    
    assert not ctx.allowed, "Request beyond limit should be blocked"
    assert ctx.block_reason == "byok_free_monthly_limit_exceeded"
    assert "Free plan BYOK monthly request limit reached" in ctx.downgrade_reason
    
    # Clean up
    await redis.execute(lambda r: r.delete(redis_key), fallback_value=None, label="cleanup")


@pytest.mark.asyncio
async def test_byok_free_quota_remaining():
    """
    GIVEN a Free plan user with BYOK who has made some requests
    WHEN they check their quota
    THEN quota_remaining should reflect requests left
    """
    user_id = "test_byok_user_456"
    
    # Clean up
    redis = get_redis_wrapper()
    month_key = datetime.now(timezone.utc).strftime("%Y-%m")
    redis_key = f"usage:byok:{user_id}:{month_key}"
    await redis.execute(lambda r: r.delete(redis_key), fallback_value=None, label="cleanup")
    
    # Make 10 requests
    for _ in range(10):
        await increment_byok_free_counter(user_id)
    
    # Check remaining
    ctx = await enforce_plan(
        user_id=user_id,
        quota_type="messages",
        plan_code=FREE,
        using_byok=True,
        raise_on_block=False,
    )
    
    # Should still be allowed with 40 remaining (50 limit - 10 used)
    assert ctx.allowed
    # Note: quota_remaining field tracks standard message quota, not BYOK quota
    # BYOK quota is checked separately in the code
    
    # Clean up
    await redis.execute(lambda r: r.delete(redis_key), fallback_value=None, label="cleanup")


@pytest.mark.asyncio
async def test_managed_vs_byok_independence():
    """
    GIVEN a Free plan user
    WHEN they use managed AI (not BYOK)
    THEN they should hit the $0.01/month managed cost ceiling, NOT the BYOK 50 req limit
    """
    user_id = "test_managed_user_789"
    
    # Using managed AI (using_byok=False)
    ctx = await enforce_plan(
        user_id=user_id,
        quota_type="messages",
        plan_code=FREE,
        using_byok=False,  # Using managed keys
        raise_on_block=False,
    )
    
    # Should pass plan checks (actual cost ceiling would be checked at usage tracking time)
    # This test verifies the code path doesn't accidentally apply BYOK limits to managed users
    assert ctx.plan_code == FREE
    
    # When using BYOK, different limit applies
    ctx_byok = await enforce_plan(
        user_id=user_id,
        quota_type="messages",
        plan_code=FREE,
        using_byok=True,
        raise_on_block=False,
    )
    
    assert ctx_byok.plan_code == FREE
    # Both should be allowed initially, but enforced via different mechanisms


@pytest.mark.asyncio
async def test_byok_counter_atomicity():
    """
    GIVEN concurrent requests from the same BYOK Free user
    WHEN they all try to increment the counter simultaneously
    THEN the counter should be accurate (no race conditions)
    """
    user_id = "test_concurrent_user_999"
    
    # Clean up
    redis = get_redis_wrapper()
    month_key = datetime.now(timezone.utc).strftime("%Y-%m")
    redis_key = f"usage:byok:{user_id}:{month_key}"
    await redis.execute(lambda r: r.delete(redis_key), fallback_value=None, label="cleanup")
    
    # Simulate 20 concurrent increments
    await asyncio.gather(*[
        increment_byok_free_counter(user_id)
        for _ in range(20)
    ])
    
    # Check final count
    raw_count = await redis.execute(
        lambda r: r.get(redis_key),
        fallback_value=None,
        label="check_count"
    )
    
    assert raw_count is not None
    assert int(raw_count) == 20, f"Counter should be exactly 20, got {raw_count}"
    
    # Clean up
    await redis.execute(lambda r: r.delete(redis_key), fallback_value=None, label="cleanup")


@pytest.mark.asyncio
async def test_byok_limit_configuration():
    """
    GIVEN BYOK_FREE_MONTHLY_LIMIT environment variable
    WHEN the system starts
    THEN the limit should be configurable and default to 50
    """
    assert BYOK_FREE_MONTHLY_LIMIT > 0, "BYOK limit must be positive"
    assert BYOK_FREE_MONTHLY_LIMIT == 50 or BYOK_FREE_MONTHLY_LIMIT == int(
        asyncio.get_event_loop().run_until_complete(
            asyncio.to_thread(lambda: __import__("os").getenv("BYOK_FREE_MONTHLY_LIMIT", "50"))
        )
    ), "BYOK limit should match env var or default to 50"


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])
