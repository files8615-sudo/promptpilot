"""
scratch/test_fixes_phase18.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Automated SRE verification tests for Phase 18 API rate limiting and Auth backoff protections.
Validates dual IP/user rate limiting, brute-force exponential lockouts, and cockpit diagnostics.
"""
from __future__ import annotations

import asyncio
import json
import pytest
from httpx import AsyncClient, ASGITransport
from api import app


@pytest.fixture(autouse=True)
def mock_redis_offline(monkeypatch):
    from tests.fakes.fake_redis import FakeRedis
    fake = FakeRedis()
    
    import shared_state
    monkeypatch.setattr(shared_state, "get_cache_redis_client", lambda: fake)
    
    from services.redis_client_wrapper import get_redis_wrapper
    monkeypatch.setattr(get_redis_wrapper(), "_get_redis", lambda: fake)


# ── 1. Test Dual IP-based & User-based Rate Limiting ──
@pytest.mark.asyncio
async def test_dual_rate_limiting_enforcement():
    from shared_state import enforce_rate_limit, rate_limit_store
    from fastapi import Request
    
    # Mock FastAPI Request
    class MockRequest:
        def __init__(self, user_id=None, ip="127.0.0.1"):
            self.state = type("State", (), {"user_id": user_id})()
            self.client = type("Client", (), {"host": ip})()
    
    # Clear local store before run
    rate_limit_store.clear()

    req_anon = MockRequest(user_id=None, ip="192.168.1.100")
    
    # A. Anon client: should hit IP limit (set to 3 for testing)
    await enforce_rate_limit(req_anon, key_prefix="test_limit", limit=3, window_seconds=10)
    await enforce_rate_limit(req_anon, key_prefix="test_limit", limit=3, window_seconds=10)
    await enforce_rate_limit(req_anon, key_prefix="test_limit", limit=3, window_seconds=10)
    
    with pytest.raises(Exception) as exc:
        await enforce_rate_limit(req_anon, key_prefix="test_limit", limit=3, window_seconds=10)
    assert exc.value.status_code == 429

    # B. Authenticated user client: should enforce both user limit and IP limit (user limit cap = 2)
    req_auth = MockRequest(user_id="user_test_99", ip="10.0.0.5")
    await enforce_rate_limit(req_auth, key_prefix="test_limit", limit=2, window_seconds=10)
    await enforce_rate_limit(req_auth, key_prefix="test_limit", limit=2, window_seconds=10)
    
    # 3rd request should hit the tighter User Limit (cap 2), raising 429
    with pytest.raises(Exception) as exc_auth:
        await enforce_rate_limit(req_auth, key_prefix="test_limit", limit=2, window_seconds=10)
    assert exc_auth.value.status_code == 429


# ── 2. Test Exponential Auth Backoff Service ──
@pytest.mark.asyncio
async def test_auth_brute_force_backoff_service():
    from services.security.auth_backoff import get_auth_backoff_service
    from fastapi import Request
    
    class MockRequest:
        def __init__(self, ip="1.1.1.1"):
            self.client = type("Client", (), {"host": ip})()
            self.headers = {"x-forwarded-for": ip}

    backoff = get_auth_backoff_service()
    req = MockRequest()

    # Clear prior states
    await backoff.record_success(req, identifier="brute_test")

    # A. Initial state: check backoff should pass without lockout
    await backoff.check_backoff(req, identifier="brute_test")

    # B. Record failure: consecutive auth failures
    await backoff.record_failure(req, identifier="brute_test")
    
    # Delay is calculated: 1.5 ** 1 = 1.5s
    # Attempting immediately should trigger a brute force lockout 429
    with pytest.raises(Exception) as exc:
        await backoff.check_backoff(req, identifier="brute_test")
    
    assert exc.value.status_code == 429
    assert exc.value.detail["error"] == "brute_force_lockout"
    assert exc.value.detail["retry_after"] > 0

    # C. Record success: clears failure lockout states
    await backoff.record_success(req, identifier="brute_test")
    await backoff.check_backoff(req, identifier="brute_test")


# ── 3. Test Suppressing OAuth Verification Brute Force Locks ──
@pytest.mark.asyncio
async def test_auth_routes_backoff_integration():
    # Force Redis to unavailable to prevent 1.0s connection timeouts in rate limiter fallback
    from services.redis_client_wrapper import get_redis_wrapper
    get_redis_wrapper().health.mark_unavailable()

    # Bypass Redis client in auth backoff service to instantly fall back to local registry
    from services.security.auth_backoff import get_auth_backoff_service
    get_auth_backoff_service()._get_redis = lambda: None

    # Send malformed Supabase access token to /auth/token
    payload = {"supabase_access_token": "invalid_signature_token_stuff"}
    
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # First failed auth attempt -> 401
        headers1 = {"Idempotency-Key": "test-backoff-1"}
        response1 = await ac.post("/auth/token", json=payload, headers=headers1)
        assert response1.status_code == 401

        # Second attempt immediately afterwards -> 429 due to brute-force lockout backoff
        headers2 = {"Idempotency-Key": "test-backoff-2"}
        response2 = await ac.post("/auth/token", json=payload, headers=headers2)
        assert response2.status_code == 429
        data = response2.json()
        assert data["detail"]["error"] == "brute_force_lockout"


# ── 4. Test SRE Cockpit Upgrades for Phase 18 ──
def test_cockpit_phase_18_diagnostics():
    from stabilization_cockpit import PHASE_EXPLAINERS
    
    # Assert Phase 18 explainers exist in Cockpit
    assert 18 in PHASE_EXPLAINERS
    assert "Rate Limiting" in PHASE_EXPLAINERS[18]["title"]
    assert "enforce_rate_limit" in PHASE_EXPLAINERS[18]["debug"]
    assert "consecutive auth failures" in PHASE_EXPLAINERS[18]["invariant"]
