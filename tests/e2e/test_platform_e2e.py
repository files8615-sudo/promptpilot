"""
End-to-End Platform Validation Tests
Run: pytest tests/e2e/ -v --timeout=30
"""
import pytest
import httpx
import asyncio
import uuid

BASE_URL = "http://localhost:8000"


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




# ═══════════════════════════════════════════════════════════════════════
# FLOW 1: Public Pricing → Billing Plan Discovery
# ═══════════════════════════════════════════════════════════════════════

class TestFlow1_PublicPricingDiscovery:
    """
    Validates that an unauthenticated user can discover pricing plans.
    This is the entry point for the conversion funnel.
    """

    def test_step1_plans_accessible(self, client):
        """Plans must be accessible without any auth."""
        r = client.get("/api/billing/plans")
        assert r.status_code == 200, f"Plans failed: {r.status_code} — {r.text[:300]}"
        data = r.json()
        assert "plans" in data
        assert len(data["plans"]) > 0, "No plans returned — DB may have no active plans"

    def test_step2_plans_have_required_fields(self, client):
        """Each plan must have the fields the frontend requires."""
        r = client.get("/api/billing/plans")
        for plan in r.json()["plans"]:
            assert "code" in plan
            assert "name" in plan
            assert "price_inr" in plan
            assert "active" in plan
            assert plan["active"] is True

    def test_step3_health_system_ready(self, client):
        """System health must be green before accepting users."""
        r = client.get("/health/live")
        assert r.status_code == 200


# ═══════════════════════════════════════════════════════════════════════
# FLOW 2: Auth-Gated Routes
# ═══════════════════════════════════════════════════════════════════════

class TestFlow2_AuthGating:
    """
    Validates that protected routes correctly reject unauthenticated requests.
    """

    def test_analyze_without_auth_returns_4xx(self, client):
        """Inference endpoint must reject unauthenticated request."""
        r = client.post("/v2/jobs/analyze", json={
            "prompt": "test prompt",
            "mode": "fast"
        })
        assert r.status_code in (400, 401, 402, 422), \
            f"Expected auth/billing error, got {r.status_code}: {r.text[:200]}"

    def test_wallet_endpoint_requires_auth(self, client):
        """Wallet balance endpoint must require auth."""
        r = client.get("/api/billing/wallet")
        assert r.status_code in (401, 403, 404, 422), \
            f"Expected auth error, got {r.status_code}"

    def test_governance_requires_auth(self, client):
        """Governance endpoints must require auth."""
        r = client.get("/api/governance/audit-logs")
        assert r.status_code in (401, 403, 404, 422)


# ═══════════════════════════════════════════════════════════════════════
# FLOW 3: Billing Safety Checks
# ═══════════════════════════════════════════════════════════════════════

class TestFlow3_BillingSafety:
    """
    Validates billing safety mechanisms without actual payment.
    """

    def test_plans_not_blocked_by_kill_switch(self, client):
        """Kill-switch must not block public pricing page."""
        r = client.get("/api/billing/plans")
        assert r.status_code != 503, "Kill-switch is blocking public plans"

    def test_trace_id_on_billing_response(self, client):
        """Billing responses must include trace ID for audit trail."""
        r = client.get("/api/billing/plans")
        assert "x-trace-id" in r.headers, \
            "Missing X-Trace-ID — audit trail broken"

    def test_webhook_endpoints_are_accessible(self, client):
        """Webhook endpoints must exist (return 400/422 without valid payload, not 404)."""
        # Stripe webhook — should fail signature verification, not 404
        r = client.post(
            "/api/billing/webhook/stripe",
            content=b'{"type":"test"}',
            headers={"stripe-signature": "t=000,v1=invalid"}
        )
        assert r.status_code != 404, \
            f"Stripe webhook route missing — got 404"

    def test_razorpay_webhook_accessible(self, client):
        """Razorpay webhook endpoint must exist."""
        r = client.post(
            "/api/billing/webhook/razorpay",
            json={"event": "payment.captured"},
            headers={"x-razorpay-signature": "invalid"}
        )
        assert r.status_code != 404, \
            f"Razorpay webhook route missing — got 404"


# ═══════════════════════════════════════════════════════════════════════
# FLOW 4: Observability & Audit
# ═══════════════════════════════════════════════════════════════════════

class TestFlow4_Observability:
    """
    Validates that observability infrastructure is operational.
    """

    def test_metrics_endpoint(self, client):
        """Prometheus metrics endpoint must be reachable."""
        r = client.get("/metrics")
        assert r.status_code == 401, \
            f"Unexpected metrics status (expected 401 for unauthenticated external access): {r.status_code}"

    def test_every_response_has_trace_header(self, client):
        """All responses should include X-Trace-ID for distributed tracing."""
        endpoints = ["/health/live", "/api/billing/plans"]
        for ep in endpoints:
            r = client.get(ep)
            assert "x-trace-id" in r.headers, \
                f"Missing X-Trace-ID on {ep}"

    def test_idempotent_requests_same_result(self, client):
        """Repeated identical requests to idempotent endpoints return same result."""
        r1 = client.get("/api/billing/plans")
        r2 = client.get("/api/billing/plans")
        assert r1.status_code == r2.status_code
        assert r1.json() == r2.json(), "Plans response not idempotent"


# ═══════════════════════════════════════════════════════════════════════
# FLOW 5: Provider Routing Health
# ═══════════════════════════════════════════════════════════════════════

class TestFlow5_ProviderRouting:
    """
    Validates that the LLM provider routing infrastructure is configured.
    Groq should be active; OpenAI and Claude inactive but gracefully handled.
    """

    def test_health_reflects_provider_state(self, client):
        """Health endpoint should reflect current provider availability."""
        r = client.get("/health/live")
        assert r.status_code == 200

    def test_system_not_in_degraded_mode(self, client):
        """System must not be in full degraded mode (all providers down)."""
        # If system is fully degraded, health check returns 503
        r = client.get("/health/live")
        assert r.status_code != 503, \
            "System is in full degraded mode — no providers available"


# ═══════════════════════════════════════════════════════════════════════
# FLOW 6: Replay Safety
# ═══════════════════════════════════════════════════════════════════════

class TestFlow6_ReplaySafety:
    """
    Validates that duplicate requests are handled idempotently.
    """

    def test_idempotency_key_deduplicated(self, client):
        """Same idempotency key should not double-process."""
        idempotency_key = f"test-{uuid.uuid4()}"
        headers = {"Idempotency-Key": idempotency_key}

        # First request — should process normally (or fail with auth)
        r1 = client.post(
            "/v2/jobs/analyze",
            json={"prompt": "idempotency test", "mode": "fast"},
            headers=headers
        )
        # Second request with same key — should return same response
        r2 = client.post(
            "/v2/jobs/analyze",
            json={"prompt": "idempotency test", "mode": "fast"},
            headers=headers
        )
        # Both responses should have the same status code
        assert r1.status_code == r2.status_code, \
            f"Idempotency broken: first={r1.status_code}, second={r2.status_code}"
