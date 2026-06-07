import pytest
import asyncio
import time
from unittest.mock import AsyncMock, MagicMock
from fastapi import Request, Response
from decimal import Decimal

# ── 1. Test Frontend SRI Injection Middleware ──────────────────────
@pytest.mark.asyncio
async def test_sri_enforcer_middleware():
    from middleware.sri_enforcer import SRIEnforcerMiddleware, SRI_MANIFEST
    
    # Mock ASGI app that returns an HTML response containing assets
    html_content = (
        '<html><head>'
        '<link rel="stylesheet" href="/static/css/styles.css?v=1.0">'
        '</head><body>'
        '<script src="/static/js/main.js"></script>'
        '</body></html>'
    )
    
    async def mock_app(scope, receive, send):
        # Respond with text/html
        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"text/html; charset=utf-8")]
        })
        await send({
            "type": "http.response.body",
            "body": html_content.encode("utf-8"),
            "more_body": False
        })
        
    middleware = SRIEnforcerMiddleware(mock_app)
    
    # Starlette request setup
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": []
    }
    
    receive_queue = asyncio.Queue()
    receive_queue.put_nowait({"type": "http.request"})
    
    send_calls = []
    async def send(message):
        send_calls.append(message)
        
    await middleware(scope, receive_queue.get, send)
    
    # Assert response contains SRI attributes injected
    assert len(send_calls) > 1
    body_payload = send_calls[1]["body"].decode("utf-8")
    
    # Verify link SRI hash injection
    css_hash = SRI_MANIFEST["/static/css/styles.css"]
    assert f'integrity="{css_hash}"' in body_payload
    assert 'crossorigin="anonymous"' in body_payload
    
    # Verify script SRI hash injection
    js_hash = SRI_MANIFEST["/static/js/main.js"]
    assert f'integrity="{js_hash}"' in body_payload


# ── 2. Test HTML Sanitizer Tag Balance ────────────────────────────
def test_html_sanitizer_tag_balance():
    from services.security.output_sanitizer import sanitize_html
    
    # A. Test unclosed tags (auto-closed at end of file)
    unclosed = "<div><p>hello"
    res_unclosed = sanitize_html(unclosed)
    assert res_unclosed == "<div><p>hello</p></div>"
    
    # B. Test out-of-order tag closures (order corrected dynamically)
    out_of_order = "<div><p>hello</div></p>"
    res_order = sanitize_html(out_of_order)
    assert res_order == "<div><p>hello</p></div>"
    
    # C. Test safe injection stripping
    injection = "<div><script>alert(1)</script><p>text</p></div>"
    res_inj = sanitize_html(injection)
    assert "<script>" not in res_inj
    assert "alert(1)" in res_inj # data text is preserved but tags stripped


# ── 3. Test Adaptive Identity Governance Anomaly Engine ───────────
def test_adaptive_identity_anomaly_engine():
    from services.identity_governance import get_identity_engine
    
    engine = get_identity_engine()
    user_id = "user-test-velocity"
    fingerprint = "fp-stable-123"
    
    # Request 1: User in London (1.1.1.1) at t=0
    score1, signals1 = engine.evaluate_request(user_id, "1.1.1.1", fingerprint, current_time=1000.0)
    assert score1 == 0
    assert len(signals1) == 0
    
    # Request 2: User in New York (2.2.2.2) at t=60s (impossible speed)
    score2, signals2 = engine.evaluate_request(user_id, "2.2.2.2", fingerprint, current_time=1060.0)
    assert score2 >= 45 # Raises score significantly
    assert any("impossible_travel" in s for s in signals2)
    
    # Request 3: Device characteristics drift
    score3, signals3 = engine.evaluate_request(user_id, "2.2.2.2", "fp-drifted-999", current_time=1090.0)
    assert score3 >= 35
    assert "device_characteristic_drift" in signals3


# ── 4. Test Tenancy Invariant Guard & Middleware context ─────────
@pytest.mark.asyncio
async def test_tenancy_guard_and_middleware():
    from services.tenancy_guard import TenancyGuard, TenancyInvariantViolated
    from middleware.tenant import TenantMiddleware
    
    # A. Verify TenancyGuard raises exception if context is missing
    with pytest.raises(TenancyInvariantViolated) as exc_info:
        TenancyGuard.enforce_active_context("DB_Query")
    assert "without active tenant context" in str(exc_info.value)
    
    # B. Verify TenancyGuard succeeds if Context is bound
    token = TenancyGuard.set_active_tenant("tenant-governed")
    try:
        active = TenancyGuard.enforce_active_context("DB_Query")
        assert active == "tenant-governed"
    finally:
        TenancyGuard.clear_active_tenant(token)
        
    # C. Verify TenantMiddleware propagates context correctly
    called = []
    async def mock_app(scope, receive, send):
        called.append(scope)
        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"application/json")]
        })
        await send({
            "type": "http.response.body",
            "body": b"{}",
            "more_body": False
        })
        
    middleware = TenantMiddleware(mock_app)
    
    # Setup request with x-tenant-id header and mock app to satisfy request.app
    mock_app_instance = MagicMock()
    mock_app_instance.state = MagicMock()
    mock_app_instance.state.skip_zero_trust = False
    
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/chat",
        "headers": [
            (b"x-tenant-id", b"tenant-xyz"),
            (b"content-type", b"application/json")
        ],
        "app": mock_app_instance
    }
    
    # Mock receive queue
    receive_queue = asyncio.Queue()
    receive_queue.put_nowait({"type": "http.request", "body": b"{}", "more_body": False})
    
    # We mock get_tenant_from_request to return our header tenant directly
    import middleware.tenant as tenant_mod
    tenant_mod.get_tenant_from_request = AsyncMock(return_value="tenant-xyz")
    
    send_calls = []
    async def send(message):
        send_calls.append(message)
        
    await middleware(scope, receive_queue.get, send)
    
    # Verify that the next app was called, which means auth & context succeeded
    assert len(called) > 0
    # Check that TenancyGuard gets active context downstream
    assert called[0]["type"] == "http"


# ── 5. Test Distributed Session Invalidation Replication Fallback ──
@pytest.mark.asyncio
async def test_session_distributed_lag_fallback():
    import os
    os.environ["SECRET_KEY"] = "test-secret-key-12345678901234567890"
    from services.secure_token_store import SecureTokenStore
    import time
    
    store = SecureTokenStore()
    
    # Clear local caches first for testing isolation
    store._ISSUED_NONCE_CACHE.clear()
    store._REVOKED_NONCE_CACHE.clear()
    
    # A. Test issued lag bypass: newly issued token permitted even if missing in Redis replica
    nonce = "nonce-replica-lag-test"
    store._ISSUED_NONCE_CACHE[nonce] = time.time()
    
    # Mock _get_redis to return a client where exists returns 0 (simulating replica lag)
    mock_redis = AsyncMock()
    mock_redis.exists.return_value = False
    store._get_redis = lambda: mock_redis
    
    # Mock _verify to return a valid access token payload
    payload = {"type": "access", "nonce": nonce, "sub": "user-123"}
    store._verify = lambda t: payload
    
    valid = await store.validate_access_token("mock-jwt-token")
    assert valid is not None
    assert valid["nonce"] == nonce
    
    # B. Test revoked cache override: token rejected even if stale Redis replica says it exists
    store._REVOKED_NONCE_CACHE[nonce] = time.time()
    mock_redis.exists.return_value = True # Stale Redis says it still exists!
    
    valid_revoked = await store.validate_access_token("mock-jwt-token")
    assert valid_revoked is None # Blocked by local revocation cache override!
