import pytest
from fastapi.testclient import TestClient
from api import app
from unittest.mock import patch, AsyncMock
from middleware.zero_trust_auth import AuthContext
import time

def test_missing_auth():
    client = TestClient(app)
    response = client.get("/api/runtime/insights/state")
    # Missing auth should be 401
    assert response.status_code == 401

def test_api_key_success():
    client = TestClient(app)
    mock_auth_ctx = AuthContext(
        user_id="test-user",
        service_id=None,
        plan_code="pro",
        jti="test-jti",
        issued_at=time.time(),
        expires_at=time.time() + 3600,
        spiffe_id=None,
        is_service_call=False,
        request_id="test-req"
    )
    mock_auth_ctx.scopes = ["admin:*"]

    # Use AsyncMock since _resolve_api_key_to_auth_context is async
    with patch("services.auth_service._resolve_api_key_to_auth_context", new_callable=AsyncMock, return_value=mock_auth_ctx):
        response = client.get("/api/runtime/insights/state", headers={"x-api-key": "sk-opt-valid.123"})
        
    # As long as it's not 401 from ZeroTrustMiddleware, the API key path in middleware is working.
    assert response.status_code != 401

def test_api_key_invalid():
    client = TestClient(app)
    # The real route will reject this without mock
    response = client.get("/api/runtime/insights/state", headers={"x-api-key": "sk-opt-invalidkey.badsecret"})
    assert response.status_code == 401
