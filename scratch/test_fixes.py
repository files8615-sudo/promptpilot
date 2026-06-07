import pytest
import asyncio
import hashlib
from unittest.mock import AsyncMock, MagicMock
from fastapi import Request, HTTPException
from decimal import Decimal

# ── 1. Test Input Guardrail Nesting & Complexity Limits ───────────
@pytest.mark.asyncio
async def test_input_guardrail_nested_depth_and_complexity():
    from services.input_guardrails import InputGuardrailMiddleware
    import json
    
    # Mock ASGI app
    mock_app = AsyncMock()
    middleware = InputGuardrailMiddleware(mock_app)
    
    # Mock Starlette/ASGI parameters
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/chat",
        "headers": [(b"content-type", b"application/json")]
    }
    
    send_calls = []
    async def send(message):
        send_calls.append(message)

    # A. Test Depth Limit (exceeding depth 10)
    deep_json = {}
    curr = deep_json
    for _ in range(12):
        curr["nested"] = {}
        curr = curr["nested"]
    curr["raw_prompt"] = "hello"
    
    body_bytes = json.dumps(deep_json).encode("utf-8")
    receive_queue = asyncio.Queue()
    receive_queue.put_nowait({"type": "http.request", "body": body_bytes, "more_body": False})
    
    await middleware(scope, receive_queue.get, send)
    
    assert not mock_app.called
    assert len(send_calls) > 0
    assert send_calls[0]["type"] == "http.response.start"
    assert send_calls[0]["status"] == 400
    
    body_message = send_calls[1]
    assert body_message["type"] == "http.response.body"
    resp_data = json.loads(body_message["body"].decode())
    assert resp_data["code"] == "PAYLOAD_LIMIT_EXCEEDED"
    assert "nesting depth" in resp_data["detail"]

    # B. Test Complexity Limit (exceeding 1000 items)
    mock_app.reset_mock()
    send_calls.clear()
    
    large_list = []
    for i in range(1005):
        large_list.append({"item": i})
    complex_json = {"items": large_list}
    
    body_bytes = json.dumps(complex_json).encode("utf-8")
    receive_queue = asyncio.Queue()
    receive_queue.put_nowait({"type": "http.request", "body": body_bytes, "more_body": False})
    
    await middleware(scope, receive_queue.get, send)
    
    assert not mock_app.called
    assert len(send_calls) > 0
    assert send_calls[0]["type"] == "http.response.start"
    assert send_calls[0]["status"] == 400
    
    body_message = send_calls[1]
    assert body_message["type"] == "http.response.body"
    resp_data = json.loads(body_message["body"].decode())
    assert resp_data["code"] == "PAYLOAD_LIMIT_EXCEEDED"
    assert "item count limit" in resp_data["detail"]


# ── 2. Test Rate Limiter Graceful FAIL-OPEN ───────────────────────
@pytest.mark.asyncio
async def test_rate_limiter_fail_open(monkeypatch):
    from services.distributed_rate_limiter import DistributedRateLimiter
    from services.redis_client_wrapper import get_redis_wrapper
    
    request_mock = MagicMock(spec=Request)
    request_mock.client.host = "1.2.3.4"
    
    wrapper = get_redis_wrapper()
    # Mock Redis health to unavailable
    from services.redis_client_wrapper import RedisHealth
    monkeypatch.setattr(wrapper.health, "_state", RedisHealth.UNAVAILABLE)
    
    # Mock local limiter to succeed
    local_limiter_mock = AsyncMock()
    local_limiter_mock.check.return_value = (True, 99)
    import services.distributed_rate_limiter as drl
    monkeypatch.setattr(drl, "get_local_limiter", lambda: local_limiter_mock)
    
    limiter = DistributedRateLimiter()
    res = await limiter.check(request_mock, scope="test_fail_open")
    
    assert res["allowed"] is True
    assert res["source"] == "local_fallback"
    assert res["remaining"] == 99
    assert local_limiter_mock.check.called


# ── 3. Test Device Fingerprinting IP Independence ─────────────────
def test_device_fingerprint_ip_independence():
    from services.secure_token_store import request_fingerprint
    
    req1 = MagicMock(spec=Request)
    req1.client.host = "192.168.1.50"
    req1.headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Accept-Language": "en-US,en;q=0.9",
        "Sec-CH-UA": '"Not/A)Brand";v="99", "Google Chrome";v="115"'
    }
    
    req2 = MagicMock(spec=Request)
    req2.client.host = "10.0.0.122" # Different IP (VPN simulation)
    req2.headers = req1.headers
    
    fp1 = request_fingerprint(req1)
    fp2 = request_fingerprint(req2)
    
    assert fp1 == fp2
    assert len(fp1) == 32
    
    # Verify different headers produce different fingerprint
    req3 = MagicMock(spec=Request)
    req3.client.host = "192.168.1.50"
    req3.headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
        "Accept-Language": "fr-FR,fr;q=0.9",
        "Sec-CH-UA": '"Not/A)Brand";v="99"'
    }
    fp3 = request_fingerprint(req3)
    assert fp1 != fp3


# ── 4. Test Economic Attack Circuit Breaker ────────────────────────
def test_economic_attack_circuit_breaker():
    from services.routing.engine import AIRoutingEconomicsEngine, RoutingRequest
    
    engine = AIRoutingEconomicsEngine()
    
    # Setup RoutingRequest under economic attack
    # The tenant has huge spend (e.g. $10,000) vs small monthly revenue ($100), yielding negative margin
    # However, the user making the current request is clean (risk_score = 0.1)
    req = RoutingRequest(
        request_id="req-123",
        user_id="user-clean",
        org_id="tenant-under-attack",
        plan_code="pro",
        raw_input="Explain quantum physics in detail.",
        mode="architect",
        wallet_balance=Decimal("200.00"),
        monthly_spend_usd=10000.0,
        monthly_revenue_usd=100.0,
        risk_score=0.1, # clean
    )
    
    decision = engine.decide(req)
    
    # Verify that the high/mid tier is NOT globally downgraded to cheap, and instead the circuit breaker bypassed the downgrade
    assert "ECON_CB:bypass_downgrade" in decision.routing_reason
    assert decision.tier in ("high", "mid") # Bypassed total collapse to "cheap"


# ── 5. Test Abuse Engine FAIL-OPEN ───────────────────────────────
@pytest.mark.asyncio
async def test_abuse_engine_fail_open(monkeypatch):
    from services.abuse.abuse_engine import AbuseEngine, AbuseCheckInput
    from services.redis_client_wrapper import get_redis_wrapper
    
    wrapper = get_redis_wrapper()
    # Mock Redis health to unavailable
    from services.redis_client_wrapper import RedisHealth
    monkeypatch.setattr(wrapper.health, "_state", RedisHealth.UNAVAILABLE)
    
    engine = AbuseEngine()
    inp = AbuseCheckInput(
        user_id="user-xyz",
        device_hash="device-123",
    )
    
    res = await engine.check(inp)
    
    assert res.allowed is True
    assert res.action == "allow"
    assert res.risk_score == 0
    assert "fail_open_redis_unavailable" in res.signals
