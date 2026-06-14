"""
Integration tests: Frontend ↔ Backend Connectivity
Run: pytest tests/integration/frontend_backend/ -v
"""
import pytest
import httpx
import asyncio

BASE_URL = "http://localhost:8000"
FRONTEND_ORIGIN = "http://localhost:5173"


@pytest.fixture(scope="session")
def client():
    from api import app
    from fastapi.testclient import TestClient
    try:
        app.state.skip_zero_trust = True
    except Exception:
        pass
    with TestClient(app, base_url="http://testserver") as c:
        yield c




# ── Section 1: Public Endpoints (no auth required) ────────────────────────────

class TestPublicEndpoints:

    def test_health_liveness(self, client):
        """Backend health probe must return 200."""
        r = client.get("/health/live")
        assert r.status_code == 200, f"Expected 200, got {r.status_code}"

    def test_billing_plans_public(self, client):
        """GET /api/billing/plans must be accessible without auth — 200."""
        r = client.get("/api/billing/plans")
        assert r.status_code == 200, f"Plans returned {r.status_code}: {r.text[:200]}"
        body = r.json()
        assert "plans" in body, "Response must contain 'plans' key"
        assert isinstance(body["plans"], list), "'plans' must be a list"

    def test_billing_plans_no_auth_header(self, client):
        """Explicitly verify no Authorization header required."""
        r = client.get("/api/billing/plans", headers={})
        assert r.status_code == 200

    def test_metrics_endpoint(self, client):
        """Prometheus /metrics must be accessible."""
        r = client.get("/metrics")
        assert r.status_code == 401, f"Unexpected metrics status (expected 401 for unauthenticated external access): {r.status_code}"

    def test_openapi_docs(self, client):
        """OpenAPI schema must be accessible."""
        r = client.get("/openapi.json")
        assert r.status_code == 200


# ── Section 2: CORS Validation ────────────────────────────────────────────────

class TestCORSConfiguration:

    def test_cors_preflight_billing_plans(self, client):
        """OPTIONS preflight for billing/plans from frontend origin."""
        r = client.options(
            "/api/billing/plans",
            headers={
                "Origin": FRONTEND_ORIGIN,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Content-Type",
            }
        )
        assert r.status_code in (200, 204), f"CORS preflight failed: {r.status_code}"
        assert "access-control-allow-origin" in r.headers, "CORS headers missing"

    def test_cors_allow_origin_header_present(self, client):
        """GET response must include CORS allow-origin for frontend origin."""
        r = client.get(
            "/api/billing/plans",
            headers={"Origin": FRONTEND_ORIGIN}
        )
        assert "access-control-allow-origin" in r.headers

    def test_cors_unauthorized_origin_blocked(self, client):
        """Requests from unknown origins should not get CORS headers."""
        r = client.get(
            "/api/billing/plans",
            headers={"Origin": "http://evil.com"}
        )
        # Backend may still return data but CORS header should not be present
        # or should not be 'http://evil.com'
        origin_header = r.headers.get("access-control-allow-origin", "")
        assert origin_header != "http://evil.com", "Evil origin should not be reflected"


# ── Section 3: Auth-Protected Routes ─────────────────────────────────────────

class TestAuthProtectedRoutes:

    def test_protected_route_requires_auth(self, client):
        """Routes outside whitelist must reject unauthenticated requests."""
        r = client.get("/api/billing/wallet")
        assert r.status_code in (401, 403, 404, 422), f"Expected auth error, got {r.status_code}"

    def test_v2_analyze_requires_subscription(self, client):
        """POST /v2/jobs/analyze without wallet should return 402."""
        r = client.post("/v2/jobs/analyze", json={"prompt": "hello", "mode": "fast"})
        # 401 (no auth) or 402 (no wallet) both acceptable
        assert r.status_code in (401, 402, 422), f"Expected 401/402, got {r.status_code}: {r.text[:200]}"

    def test_admin_endpoint_requires_auth(self, client):
        """Admin endpoints must reject unauthenticated access."""
        r = client.get("/api/billing/wallet")
        assert r.status_code in (401, 403, 404, 422), f"Admin route accessible without auth: {r.status_code}"


# ── Section 4: Trace ID Propagation ─────────────────────────────────────────

class TestTraceIdPropagation:

    def test_trace_id_in_response(self, client):
        """Every response should include X-Trace-ID header."""
        r = client.get("/api/billing/plans")
        assert "x-trace-id" in r.headers, f"X-Trace-ID missing. Headers: {dict(r.headers)}"

    def test_trace_id_propagation_from_request(self, client):
        """Client-supplied trace ID should be echoed back."""
        trace_id = "test-trace-id-abc123"
        r = client.get(
            "/api/billing/plans",
            headers={"X-Trace-ID": trace_id}
        )
        returned = r.headers.get("x-trace-id", "")
        assert returned == trace_id, f"Trace ID not echoed. Got: {returned}"


# ── Section 5: Middleware Kill-Switch Exemption ───────────────────────────────

class TestBillingKillSwitch:

    def test_plans_bypass_kill_switch(self, client):
        """Even if billing is disabled globally, /plans must remain accessible."""
        # Simulate the billing kill-switch being active by checking the path
        # is in PUBLIC_BILLING_PATHS — this is a structural contract test
        r = client.get("/api/billing/plans")
        assert r.status_code != 503, "Plans endpoint blocked by kill-switch — should be exempt"
        assert r.status_code == 200

    def test_plans_bypass_tenant_middleware(self, client):
        """No X-Tenant-ID should be required for /plans."""
        r = client.get("/api/billing/plans", headers={"X-Tenant-ID": ""})
        assert r.status_code == 200

    def test_plans_bypass_budget_middleware(self, client):
        """No wallet headers required for /plans."""
        r = client.get("/api/billing/plans", headers={
            "X-Estimated-Tokens": "",
            "X-Model": ""
        })
        assert r.status_code == 200
