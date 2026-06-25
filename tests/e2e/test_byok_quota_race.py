"""
E2E BYOK Quota Race Condition Tests
Verifies that BYOK free tier quota counter is atomic under concurrent load.
"""
import asyncio
import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_byok_quota_concurrent_no_bypass():
    """
    50 concurrent BYOK requests from same user should enforce quota correctly.
    Free tier has 50 req/month cap - 51st request should be blocked.
    """
    from api import app
    from services.redis_client_wrapper import get_redis_wrapper
    from datetime import datetime, timezone
    
    wrapper = get_redis_wrapper()
    test_user_id = "test-byok-race-user"
    month_key = datetime.now(timezone.utc).strftime("%Y-%m")
    redis_key = f"usage:byok:{test_user_id}:{month_key}"
    
    await wrapper.execute(
        lambda r: r.delete(redis_key),
        fallback_value=None,
        label="cleanup_test_key"
    )
    
    async def make_byok_request(session_id):
        async with AsyncClient(app=app, base_url="http://test") as client:
            response = await client.post(
                "/v2/jobs/analyze",
                json={
                    "raw_prompt": f"test prompt {session_id}",
                    "using_byok": True
                },
                headers={
                    "Authorization": f"Bearer test-free-user-{test_user_id}",
                    "X-API-Key": "sk-opt-testkey123.secret"
                }
            )
            return response.status_code
    
    results = await asyncio.gather(
        *[make_byok_request(i) for i in range(52)],
        return_exceptions=True
    )
    
    success_count = sum(1 for r in results if r == 200)
    blocked_count = sum(1 for r in results if r == 402)
    
    assert success_count == 50, f"Expected exactly 50 successful requests, got {success_count}"
    assert blocked_count >= 2, f"Expected at least 2 blocked requests, got {blocked_count}"
    
    final_count = await wrapper.execute(
        lambda r: r.get(redis_key),
        fallback_value=None,
        label="verify_final_count"
    )
    assert int(final_count or 0) == 50, "Counter should be exactly 50 after race"
