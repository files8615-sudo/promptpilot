import pytest
import asyncio
import time
import hashlib
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from database.models import User, UsageEvent, AsyncSessionLocal
from services.provider_health import provider_health_tracker
from services.drift_protection import get_drift_protector
from services.semantic_cache import get_multi_layer_cache
from services.model_gateway import ModelGatewayResponse, ModelUsage
from tests.fakes.fake_redis import FakeRedis

@pytest.fixture(scope="function")
def auth_headers(monkeypatch):
    async def _fake_verify_token(token: str):
        if token == "valid-test-token":
            return {"sub": "api-test-user"}
        return None

    monkeypatch.setattr("services.auth_service.verify_token", _fake_verify_token)
    monkeypatch.setattr("auth.verify_token", _fake_verify_token)
    return {"Authorization": "Bearer valid-test-token"}

@pytest.fixture(scope="function", autouse=True)
def mock_redis_and_cache(monkeypatch):
    # Set cache enabled
    monkeypatch.setattr("services.semantic_cache.ENABLE_SEMANTIC_CACHE", True)
    
    # Fake redis client
    fake_r = FakeRedis()
    monkeypatch.setattr("shared_state.get_cache_redis_client", lambda: fake_r)
    
    # Make sure redis wrapper is healthy
    from services.redis_client_wrapper import get_redis_wrapper, RedisHealth
    wrapper = get_redis_wrapper()
    wrapper.health._state = RedisHealth.HEALTHY
    wrapper.health._window.clear()
    
    return fake_r

@pytest.mark.asyncio
async def test_provider_health_tracker(mock_redis_and_cache):
    """Test ProviderHealthTracker tracks attempts and identifies degradation."""
    provider = "test-prov"
    model = "test-mod"
    
    attempts_key = f"health:{provider}:{model}:attempts"
    degraded_key = f"health:{provider}:{model}:degraded"
    
    # Initial status
    is_deg = await provider_health_tracker.is_degraded(provider, model)
    assert is_deg is False

    # 2. Record several failures (6 failures, 0 successes to trigger error rate >= 30%)
    for _ in range(6):
        await provider_health_tracker.record_attempt(provider, model, success=False, latency_ms=200, error_type="TestError")
        
    is_deg = await provider_health_tracker.is_degraded(provider, model)
    assert is_deg is True
    
    # 3. Retrieve all provider metrics
    metrics = await provider_health_tracker.get_all_provider_metrics()
    assert provider in metrics
    assert model in metrics[provider]
    assert metrics[provider][model]["success_rate"] == 0.0
    assert metrics[provider][model]["total_attempts"] == 6

    # Cleanup
    await mock_redis_and_cache.delete(attempts_key, degraded_key)

@pytest.mark.asyncio
async def test_drift_protector_credit_drift(unique_user):
    """Test DriftProtector computes credit/margin drift correctly using DB events."""
    dp = get_drift_protector()
    
    # Setup baseline so detector loop doesn't fail
    await dp.set_golden_baseline(
        mode="BALANCED",
        compression_cap=0.30,
        similarity_threshold=0.92,
        router_confidence_min=0.60,
        created_by="admin"
    )

    # 1. Test when no events are present
    async with AsyncSessionLocal() as db:
        from sqlalchemy import delete
        await db.execute(delete(UsageEvent))
        await db.commit()

    report = await dp.check_credit_drift()
    assert report["status"] == "healthy"
    assert report["margin_pct"] == 100.0

    # 2. Add usage events with high margin (points = 100, cost = 0.05 USD)
    # Revenue = 100 * 0.0025 = 0.25 USD. Margin = (0.25 - 0.05) / 0.25 = 80%
    async with AsyncSessionLocal() as db:
        event_1 = UsageEvent(
            request_id="req-test-1",
            user_id="test-user-id",
            model="gpt-4o-mini",
            provider="openai",
            input_tokens=100,
            output_tokens=100,
            estimated_cost_usd=0.05,
            energy_points_used=100.0,
            created_at=datetime.now(timezone.utc)
        )
        db.add(event_1)
        await db.commit()

    report = await dp.check_credit_drift()
    assert report["status"] == "healthy"
    assert report["margin_pct"] == 80.0
    assert report["total_cost_usd"] == 0.05
    assert report["total_revenue_usd"] == 0.25

    # 3. Add usage event with low margin/loss (points = 10, cost = 0.50 USD)
    # Revenue = 10 * 0.0025 = 0.025 USD. Cost = 0.50 USD. Margin = (0.025 - 0.50) / 0.025 = -1900%
    async with AsyncSessionLocal() as db:
        event_2 = UsageEvent(
            request_id="req-test-2",
            user_id="test-user-id",
            model="gpt-4o",
            provider="openai",
            input_tokens=1000,
            output_tokens=1000,
            estimated_cost_usd=0.50,
            energy_points_used=10.0,
            created_at=datetime.now(timezone.utc)
        )
        db.add(event_2)
        await db.commit()

    report = await dp.check_credit_drift()
    assert report["status"] == "critical"
    assert report["margin_pct"] < 10.0

    # Cleanup DB
    async with AsyncSessionLocal() as db:
        await db.execute(delete(UsageEvent))
        await db.commit()

@pytest.mark.asyncio
async def test_semantic_cache_workspace_scoping(mock_redis_and_cache):
    """Test that MultiLayerCache lookup isolates results by workspace_id."""
    cache = get_multi_layer_cache()
    prompt = "def calculate_factorial(n): return 1 if n <= 1 else n * calculate_factorial(n-1)"
    response = {"choices": [{"message": {"role": "assistant", "content": "factorial implementation"}}]}
    user_id = "user-test"
    org_id = 9
    
    # Store with workspace_id = 42
    await cache.store(
        prompt=prompt,
        response=response,
        user_id=user_id,
        org_id=org_id,
        workspace_id=42
    )

    # 1. Test workspace_id=42 lookup (hits workspace scoping or exact L1 match)
    hit = await cache.lookup(
        prompt=prompt,
        user_id=user_id,
        org_id=org_id,
        workspace_id=42
    )
    assert hit is not None

    # 2. Delete L1 exact key to force L2/L3 lookup (which is workspace scoped)
    prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()[:16]
    l1_key = f"cache:l1:exact:{user_id}:{prompt_hash}"
    await mock_redis_and_cache.delete(l1_key)

    # Lookup with same workspace_id -> hit L2/L3 semantic cache
    hit2 = await cache.lookup(
        prompt=prompt,
        user_id=user_id,
        org_id=org_id,
        workspace_id=42
    )
    assert hit2 is not None
    assert hit2["layer"] in ("L2", "L3")

    # Lookup with different workspace_id -> miss (isolated scoping)
    miss = await cache.lookup(
        prompt=prompt,
        user_id=user_id,
        org_id=org_id,
        workspace_id=99
    )
    assert miss is None

def test_observability_metrics_route(client, auth_headers):
    """Test the newly added /v1/observability/metrics route."""
    response = client.get("/v1/observability/metrics", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert "cache" in data
    assert "margin" in data
    assert "providers" in data
    assert "hit_rate_pct" in data["cache"]
    assert "credits_charged_usd" in data["margin"]
