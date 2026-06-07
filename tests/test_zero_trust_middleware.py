from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
import pytest
import sys
import types

from api import app
from middleware import zero_trust_auth
from services.auth_service import get_current_user_required
import auth


@pytest.fixture(autouse=True)
def disable_skip_heavy(monkeypatch):
    monkeypatch.setenv("SKIP_HEAVY_STARTUP", "0")


@pytest.fixture(scope="function")
def client():
    app.dependency_overrides[get_current_user_required] = lambda: "test-sub-id"

    original_verify_token = auth.verify_token

    async def mock_verify_token(token: str):
        return {"sub": "test-user-id", "tenant_id": "test-tenant", "jti": "test-jti"}

    auth.verify_token = mock_verify_token
    
    # Ensure zero trust middleware is active for these tests
    try:
        app.state.skip_zero_trust = False
    except Exception:
        pass

    test_client = TestClient(app)
    try:
        yield test_client
    finally:
        app.dependency_overrides.pop(get_current_user_required, None)
        auth.verify_token = original_verify_token
        test_client.close()


if not any(getattr(route, "path", None) == "/api/zero-trust/test" for route in app.routes):
    @app.get("/api/zero-trust/test")
    async def _zero_trust_test_endpoint(request: Request):
        auth = getattr(request.state, "auth", None)
        return {
            "ok": True,
            "user_id": getattr(auth, "user_id", None),
            "service_id": getattr(auth, "service_id", None),
        }


if not any(getattr(route, "path", None) == "/api/internal/secure-test" for route in app.routes):
    @app.get("/api/internal/secure-test")
    async def _zero_trust_internal_test_endpoint(request: Request):
        auth = getattr(request.state, "auth", None)
        return {
            "ok": True,
            "service_id": getattr(auth, "service_id", None),
            "spiffe_id": getattr(auth, "spiffe_id", None),
        }


ALLOWED_SPIFFE = "URI=spiffe://ai-saas.prod/ns/ai-saas/sa/api-service"


def _mock_user_claims() -> dict:
    return {
        "sub": "user-123",
        "tenant_id": "test-tenant",
        "jti": "user-jti-123",
        "exp": 9_999_999_999,
        "iat": 1,
        "plan": "pro",
    }


def _mock_service_claims() -> dict:
    return {
        "sub": "spiffe://ai-saas.prod/ns/ai-saas/sa/api-service",
        "jti": "service-jti-123",
        "exp": 9_999_999_999,
        "iat": 1,
    }


def _install_fake_spire_client(monkeypatch, client_cls):
    root = types.ModuleType("pyspiffe")
    workloadapi = types.ModuleType("pyspiffe.workloadapi")
    default_client = types.ModuleType("pyspiffe.workloadapi.default_workload_api_client")
    default_client.DefaultWorkloadApiClient = client_cls
    monkeypatch.setitem(sys.modules, "pyspiffe", root)
    monkeypatch.setitem(sys.modules, "pyspiffe.workloadapi", workloadapi)
    monkeypatch.setitem(
        sys.modules,
        "pyspiffe.workloadapi.default_workload_api_client",
        default_client,
    )


def test_service_validator_rejects_forged_jwt_without_unverified_decode(monkeypatch):
    class RejectingSpireClient:
        def validate_jwt_svid(self, token, audience):
            raise ValueError("invalid signature")

    def fail_if_called(*args, **kwargs):
        raise AssertionError("jwt.decode must not be used for service JWT fallback")

    _install_fake_spire_client(monkeypatch, RejectingSpireClient)
    monkeypatch.setattr("jwt.decode", fail_if_called)

    with pytest.raises(HTTPException) as exc:
        zero_trust_auth.ServiceJWTValidator().decode("aaa.bbb.ccc")

    assert exc.value.status_code == 401
    assert exc.value.detail == "Service JWT validation failed"


def test_service_validator_rejects_invalid_signature_from_spire(monkeypatch):
    class InvalidSignatureSpireClient:
        def validate_jwt_svid(self, token, audience):
            raise ValueError("signature verification failed")

    _install_fake_spire_client(monkeypatch, InvalidSignatureSpireClient)

    with pytest.raises(HTTPException) as exc:
        zero_trust_auth.ServiceJWTValidator().decode("aaa.bbb.ccc")

    assert exc.value.status_code == 401
    assert exc.value.detail == "Service JWT validation failed"


def test_service_validator_rejects_expired_jwt_svid(monkeypatch):
    class ExpiredSpireClient:
        def validate_jwt_svid(self, token, audience):
            raise ValueError("token expired")

    _install_fake_spire_client(monkeypatch, ExpiredSpireClient)

    with pytest.raises(HTTPException) as exc:
        zero_trust_auth.ServiceJWTValidator().decode("aaa.bbb.ccc")

    assert exc.value.status_code == 401
    assert exc.value.detail == "Service JWT validation failed"


def test_service_validator_rejects_malformed_spiffe_identity(monkeypatch):
    class MalformedSpiffeClient:
        def validate_jwt_svid(self, token, audience):
            return {
                "sub": "https://attacker.example/ns/ai-saas/sa/api-service",
                "jti": "jti-1",
                "exp": 9_999_999_999,
                "iat": 1,
            }

    _install_fake_spire_client(monkeypatch, MalformedSpiffeClient)

    with pytest.raises(HTTPException) as exc:
        zero_trust_auth.ServiceJWTValidator().decode("aaa.bbb.ccc")

    assert exc.value.status_code == 401
    assert exc.value.detail == "JWT sub is not a SPIFFE ID"


def test_service_validator_rejects_when_spire_unavailable(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyspiffe", None)
    monkeypatch.delitem(
        sys.modules,
        "pyspiffe.workloadapi.default_workload_api_client",
        raising=False,
    )

    with pytest.raises(HTTPException) as exc:
        zero_trust_auth.ServiceJWTValidator().decode("aaa.bbb.ccc")

    assert exc.value.status_code == 401
    assert "SPIRE workload API unavailable" in exc.value.detail


def test_zero_trust_middleware_is_mounted_with_replay_store():
    zero_trust_layers = [
        middleware
        for middleware in app.user_middleware
        if middleware.cls is zero_trust_auth.ZeroTrustMiddleware
    ]

    assert len(zero_trust_layers) == 1
    assert "redis" in zero_trust_layers[0].kwargs


def test_replay_attack_is_rejected(client, monkeypatch):
    seen_jti: set[str] = set()

    async def fake_check_and_mark(self, jti: str, expires_at: float) -> None:
        if jti in seen_jti:
            raise HTTPException(status_code=401, detail="Token replay detected")
        seen_jti.add(jti)

    # Monkeypatch the JWT validator decode method - synchronous, not async
    def mock_jwt_decode(self, token: str) -> dict:
        return _mock_user_claims()
    
    monkeypatch.setattr(zero_trust_auth.JWTValidator, "decode", mock_jwt_decode)
    monkeypatch.setattr(zero_trust_auth.ReplayGuard, "check_and_mark", fake_check_and_mark)
    
    # Also mock auth.verify_token() so fake tokens don't fail downstream
    async def mock_verify(token: str):
        return _mock_user_claims()
    import auth
    monkeypatch.setattr(auth, "verify_token", mock_verify)

    headers = {
        "Authorization": "Bearer test-user-token",
        "X-Tenant-ID": "test-tenant",
    }

    first = client.get("/api/zero-trust/test", headers=headers)
    second = client.get("/api/zero-trust/test", headers=headers)

    assert first.status_code == 200
    assert second.status_code == 401
    assert second.json()["error"] == "Token replay detected"


def test_invalid_request_signature_is_rejected(client, monkeypatch):
    async def allow_once(self, jti: str, expires_at: float) -> None:
        return None

    monkeypatch.setattr(zero_trust_auth.JWTValidator, "decode", lambda self, token: _mock_user_claims())
    monkeypatch.setattr(zero_trust_auth.ReplayGuard, "check_and_mark", allow_once)
    monkeypatch.setattr(zero_trust_auth.RequestSigningVerifier, "verify", lambda self, body, signature_header: False)

    headers = {
        "Authorization": "Bearer test-user-token",
        "X-Signature": "sha256=invalid-signature",
    }

    response = client.get("/api/zero-trust/test", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"] == "Invalid request signature"


def test_forged_service_jwt_is_rejected(client, monkeypatch):
    async def allow_once(self, jti: str, expires_at: float) -> None:
        return None

    def reject_forged(self, token: str):
        raise HTTPException(status_code=401, detail="Service JWT validation failed")

    monkeypatch.setattr(zero_trust_auth, "HMAC_SIGNING_SECRET", "")
    monkeypatch.setattr(zero_trust_auth.ReplayGuard, "check_and_mark", allow_once)
    monkeypatch.setattr(zero_trust_auth.ServiceJWTValidator, "decode", reject_forged)

    headers = {
        "X-Service-Token": "forged-service-token",
        "X-Forwarded-Client-Cert": ALLOWED_SPIFFE,
    }

    response = client.get("/api/internal/secure-test", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"] == "Service JWT validation failed"


def test_missing_spiffe_identity_is_rejected(client, monkeypatch):
    async def allow_once(self, jti: str, expires_at: float) -> None:
        return None

    monkeypatch.setattr(zero_trust_auth, "HMAC_SIGNING_SECRET", "")
    monkeypatch.setattr(zero_trust_auth.ReplayGuard, "check_and_mark", allow_once)
    monkeypatch.setattr(zero_trust_auth.ServiceJWTValidator, "decode", lambda self, token: _mock_service_claims())

    headers = {
        "X-Service-Token": "valid-service-token",
    }

    response = client.get("/api/internal/secure-test", headers=headers)

    assert response.status_code == 401
    assert "SPIFFE" in response.json()["error"]


def test_service_jwt_subject_must_match_spiffe_identity(client, monkeypatch):
    async def allow_once(self, jti: str, expires_at: float) -> None:
        return None

    def mismatched_service_claims(self, token: str) -> dict:
        claims = _mock_service_claims()
        claims["sub"] = "spiffe://ai-saas.prod/ns/ai-saas/sa/payment-worker"
        return claims

    monkeypatch.setattr(zero_trust_auth, "HMAC_SIGNING_SECRET", "")
    monkeypatch.setattr(zero_trust_auth.ReplayGuard, "check_and_mark", allow_once)
    monkeypatch.setattr(zero_trust_auth.ServiceJWTValidator, "decode", mismatched_service_claims)

    headers = {
        "X-Service-Token": "valid-service-token",
        "X-Forwarded-Client-Cert": ALLOWED_SPIFFE,
        "X-Tenant-ID": "test-tenant",
    }

    response = client.get("/api/internal/secure-test", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"].startswith("Untrusted service identity")


def test_missing_required_hmac_signature_is_rejected(client, monkeypatch):
    async def allow_once(self, jti: str, expires_at: float) -> None:
        return None

    monkeypatch.setattr(zero_trust_auth, "HMAC_SIGNING_SECRET", "test-signing-secret")
    monkeypatch.setattr(zero_trust_auth.ReplayGuard, "check_and_mark", allow_once)
    monkeypatch.setattr(zero_trust_auth.ServiceJWTValidator, "decode", lambda self, token: _mock_service_claims())

    headers = {
        "X-Service-Token": "valid-service-token",
        "X-Forwarded-Client-Cert": ALLOWED_SPIFFE,
    }

    response = client.get("/api/internal/secure-test", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"] == "Missing request signature"


def test_expired_user_token_is_rejected(client, monkeypatch):
    def reject_expired(self, token: str):
        raise HTTPException(status_code=401, detail="Token expired")

    monkeypatch.setattr(zero_trust_auth.JWTValidator, "decode", reject_expired)

    response = client.get("/api/zero-trust/test", headers={"Authorization": "Bearer expired-token"})

    assert response.status_code == 401
    assert response.json()["error"] == "Token expired"


def test_internal_service_to_service_auth_succeeds(client, monkeypatch):
    async def allow_once(self, jti: str, expires_at: float) -> None:
        return None

    async def mock_svc_decode(self, token: str) -> dict:
        return _mock_service_claims()
    
    monkeypatch.setattr(zero_trust_auth, "HMAC_SIGNING_SECRET", "")
    monkeypatch.setattr(zero_trust_auth.ServiceJWTValidator, "decode", mock_svc_decode)
    monkeypatch.setattr(zero_trust_auth.ReplayGuard, "check_and_mark", allow_once)
    
    # Also mock auth.verify_token() so fake tokens don't fail downstream
    async def mock_verify(token: str):
        return _mock_service_claims()
    import auth
    monkeypatch.setattr(auth, "verify_token", mock_verify)

    headers = {
        "X-Service-Token": "valid-service-token",
        "X-Forwarded-Client-Cert": ALLOWED_SPIFFE,
    }

    response = client.get("/api/internal/secure-test", headers=headers)

    assert response.status_code == 200
    assert response.json()["service_id"] == "spiffe://ai-saas.prod/ns/ai-saas/sa/api-service"
    assert response.json()["spiffe_id"] == "spiffe://ai-saas.prod/ns/ai-saas/sa/api-service"


def test_websocket_route_remains_compatible(client, monkeypatch):
    async def fake_verify_token(token: str):
        return {"sub": "user-123"}

    monkeypatch.setattr("api.verify_token", fake_verify_token)

    with client.websocket_connect(
        "/ws/analytics",
        headers={"origin": "http://localhost:3000"},
        subprotocols=["auth.bearer", "auth.token.test-websocket-token"],
    ):
        pass


def test_zero_trust_metrics_are_exposed(client):
    response = client.get("/metrics")

    assert response.status_code == 200
    assert "zero_trust_rejections_total" in response.text
    assert "zero_trust_spiffe_validation_failures_total" in response.text
    assert "zero_trust_replay_attempts_total" in response.text
    assert "zero_trust_signature_mismatch_total" in response.text
    assert "zero_trust_auth_latency_seconds" in response.text
    assert "zero_trust_service_jwt_validation_total" in response.text
    assert "zero_trust_spire_availability_total" in response.text
    assert "zero_trust_privilege_escalation_attempts_total" in response.text
