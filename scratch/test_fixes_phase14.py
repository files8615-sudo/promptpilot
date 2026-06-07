"""
scratch/test_fixes_phase14.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Automated verification tests for Phase 14 strategic hardening systems.
Validates dynamic fail-open/closed rate limit toggles, dual-admin multi-sig validation,
step-up anomaly challenge registry, and session epoch replica lag sync.
"""
from __future__ import annotations

import os
os.environ["SECRET_KEY"] = "test-secret-key-12345678901234567890"

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException


# ── 1. Test Fail-Open / Fail-Closed Enforcement Severity ──
@pytest.mark.asyncio
async def test_enforcement_severity_dynamic_toggle():
    from services.distributed_rate_limiter import DistributedRateLimiter
    from services.abuse.abuse_engine import AbuseEngine, AbuseCheckInput
    from secure_config import get_secure_config
    
    cfg = get_secure_config()
    
    # Mock Redis wrapper health to unavailable
    from services.redis_client_wrapper import get_redis_wrapper
    wrapper = get_redis_wrapper()
    wrapper.health.mark_unavailable()
    
    # Scenario A: strict-enforce mode (fail-closed)
    os.environ["PLATFORM_ENFORCEMENT_SEVERITY"] = "strict-enforce"
    if hasattr(cfg, "platform_enforcement_severity"):
        cfg.platform_enforcement_severity = "strict-enforce"
        
    limiter = DistributedRateLimiter()
    mock_request = MagicMock()
    mock_request.client.host = "127.0.0.1"
    
    with pytest.raises(HTTPException) as exc_info:
        await limiter.check(mock_request, user_id="user-fail-closed")
    assert exc_info.value.status_code == 503
    
    # Test AbuseEngine in strict-enforce
    engine = AbuseEngine()
    inp = AbuseCheckInput(user_id="user-fail-closed", device_hash="dev-123")
    res = await engine.check(inp)
    assert res.allowed is False
    assert res.action == "block"
    assert "fail_closed_redis_unavailable" in res.signals
    
    # Scenario B: survivability-first mode (fail-open)
    os.environ["PLATFORM_ENFORCEMENT_SEVERITY"] = "survivability-first"
    if hasattr(cfg, "platform_enforcement_severity"):
        cfg.platform_enforcement_severity = "survivability-first"
        
    # Rate limiter fallback
    res_limiter = await limiter.check(mock_request, user_id="user-fail-open")
    assert res_limiter["allowed"] is True
    assert res_limiter["source"] == "local_fallback"
    
    # AbuseEngine fallback
    res_abuse = await engine.check(inp)
    assert res_abuse.allowed is True
    assert res_abuse.action == "allow"
    assert "fail_open_redis_unavailable" in res_abuse.signals
    
    # Restore Redis wrapper health
    wrapper.health.record_success()


# ── 2. Test Dual-Signature Multi-Sig Authorization ──
def test_dual_signature_policy_authorization():
    from policy_engine.crypto.signer import PolicySigner
    
    # Setup administrators keys (hmac secrets)
    admin_key_1 = b"admin-secret-key-1-very-secure-key"
    admin_key_2 = b"admin-secret-key-2-very-secure-key"
    admin_key_3 = b"admin-secret-key-3-very-secure-key"
    
    signer = PolicySigner(admin_keys=[admin_key_1, admin_key_2, admin_key_3])
    
    content = '{"policy": "EnterpriseCompliance"}'
    
    # Case A: Dual-signing with two independent keys (Valid)
    valid_envelope = signer.sign_policy_multisig(content, keys=[admin_key_1, admin_key_2])
    extracted = signer.verify_and_extract(valid_envelope)
    assert extracted["content"] == content
    assert len(extracted["signatures"]) == 2
    
    # Case B: Single signing (Invalid)
    single_envelope = signer.sign_policy_multisig(content, keys=[admin_key_1])
    with pytest.raises(ValueError) as exc_info:
        signer.verify_and_extract(single_envelope)
    assert "Insufficient signatures" in str(exc_info.value)
    
    # Case C: Double-signing using the same key (Invalid)
    same_envelope = signer.sign_policy_multisig(content, keys=[admin_key_1, admin_key_1])
    with pytest.raises(ValueError) as exc_info:
        signer.verify_and_extract(same_envelope)
    assert "Insufficient signatures" in str(exc_info.value)


# ── 3. Test Step-up Anomaly Challenge Registry ──
@pytest.mark.asyncio
async def test_step_up_challenge_registry():
    from services.security.challenge_registry import get_challenge_registry
    from routers.auth import _require_authenticated_user
    
    registry = get_challenge_registry()
    user_id = "user-traveller-1"
    
    # Verify no flag initially
    assert registry.is_step_up_required(user_id) is False
    
    # Flag user
    registry.flag_user(user_id, scope="impossible_travel")
    assert registry.is_step_up_required(user_id) is True
    
    # Mock request and access token store to satisfy auth
    mock_request = MagicMock()
    mock_request.headers = {"Authorization": "Bearer mock-jwt-1"}
    
    # Mock token validation
    mock_store = MagicMock()
    mock_store.validate_access_token = AsyncMock(return_value={"sub": user_id, "email": "user1@domain.com"})
    
    import routers.auth as auth_mod
    original_store = auth_mod.get_secure_token_store
    auth_mod.get_secure_token_store = lambda: mock_store
    
    try:
        # Require authentication should trigger challenge required exception
        with pytest.raises(HTTPException) as exc_info:
            await _require_authenticated_user(mock_request)
        
        assert exc_info.value.status_code == 403
        error_detail = exc_info.value.detail
        assert error_detail["error"] == "challenge_required"
        challenge_id = error_detail["challenge_id"]
        assert challenge_id.startswith("chal_")
        
        # Verify challenge registry holds challenge and OTP is correct
        verified = registry.verify_challenge(challenge_id, "123456")
        assert verified is True
        
        # Verify user is unflagged and access is restored
        assert registry.is_step_up_required(user_id) is False
        uid, email = await _require_authenticated_user(mock_request)
        assert uid == user_id
        
    finally:
        auth_mod.get_secure_token_store = original_store


# ── 4. Test Session Epoch Sync Lag Protection ──
@pytest.mark.asyncio
async def test_session_epoch_sync_replica_lag_bypass():
    from services.secure_token_store import SecureTokenStore
    
    store = SecureTokenStore()
    store._replica_session_epoch = 0
    
    # Prepare token with epoch = 5
    payload = {"type": "access", "nonce": "nonce-epoch-test", "sub": "user-epoch", "epoch": 5}
    store._verify = lambda t: payload
    
    # Mock Redis wrapper health & master client
    mock_redis = AsyncMock()
    mock_redis.exists.return_value = True
    store._get_redis = lambda: mock_redis
    
    # Token has epoch = 5, replica epoch is 0. Mismatch triggers lag bypass!
    valid = await store.validate_access_token("mock-token")
    assert valid is not None
    assert store._replica_session_epoch == 5
    # Verify it checked exists directly on master
    mock_redis.exists.assert_called_with("sec:nonce:nonce-epoch-test")
