"""
Tests verifying that the X-Loadtest-Bypass header is no longer a functional
authentication bypass. The bypass was removed as a critical security finding
(BX-1). These tests document the post-remediation expected behavior:
sending X-Loadtest-Bypass without valid credentials must still return 401.
"""
import pytest
from fastapi.testclient import TestClient


class TestLoadTestBypassRemoved:
    """Verify that the loadtest bypass is fully removed from all environments."""

    def test_cors_options_still_works(self, client):
        """CORS preflight must still succeed (bypass removal must not break CORS)."""
        response = client.options(
            "/v2/jobs/analyze",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization, Idempotency-Key",
            },
        )
        # CORS preflight should return 200; auth is not checked for OPTIONS
        assert response.status_code == 200

    def test_bypass_header_does_not_skip_auth(self, client):
        """X-Loadtest-Bypass header must NOT bypass authentication.

        Before BX-1 remediation the bypass was honoured when ENABLE_LOADTEST_BYPASS=1.
        After remediation, the header is completely ignored by the middleware and the
        request is evaluated purely on the Authorization / x-api-key credential.
        """
        payload = {"raw_prompt": "Hello this is a test prompt with at least five characters"}
        response = client.post(
            "/v2/jobs/analyze",
            json=payload,
            headers={
                "Origin": "http://localhost:5173",
                # Bypass header is now a no-op — no Authorization supplied
                "X-Loadtest-Bypass": "1",
                "Idempotency-Key": "test-key-12345",
            },
        )
        # Must return 401 — the bypass is no longer honoured
        assert response.status_code == 401, (
            f"X-Loadtest-Bypass header bypassed authentication (got {response.status_code})! "
            "The bypass must be fully removed from the middleware."
        )

    def test_post_without_auth(self, client):
        """POST request without credentials must return 401."""
        payload = {"raw_prompt": "Hello this is a test prompt with at least five characters"}
        response = client.post(
            "/v2/jobs/analyze",
            json=payload,
            headers={
                "Origin": "http://localhost:5173",
                "Idempotency-Key": "test-key-123456",
            },
        )
        assert response.status_code == 401

    def test_bypass_header_rejected_in_all_environments(self, client, monkeypatch):
        """Bypass must be rejected even when ENABLE_LOADTEST_BYPASS=1 env var is set.

        The middleware no longer reads this env var; setting it must have no effect.
        """
        monkeypatch.setenv("ENABLE_LOADTEST_BYPASS", "1")
        monkeypatch.setenv("ENV", "test")

        payload = {"raw_prompt": "Hello this is a test prompt with at least five characters"}
        response = client.post(
            "/v2/jobs/analyze",
            json=payload,
            headers={
                "Origin": "http://localhost:5173",
                "X-Loadtest-Bypass": "1",
                "Idempotency-Key": "test-key-123456",
            },
        )
        assert response.status_code == 401, (
            f"Bypass was activated by env var ENABLE_LOADTEST_BYPASS (got {response.status_code}). "
            "The env var must be removed from middleware logic."
        )

    def test_authenticated_request_works(self, client):
        """A request with a valid Bearer token must NOT be blocked by 401."""
        payload = {"raw_prompt": "Hello this is a test prompt with at least five characters"}
        response = client.post(
            "/v2/jobs/analyze",
            json=payload,
            headers={
                "Authorization": "Bearer test-token",
                "Idempotency-Key": "test-key-auth-789",
            },
        )
        # Should reach the router (202 accepted, 422 validation error, 400, 404 etc.)
        # but must NOT be 401 (auth check must pass with a valid Bearer token)
        assert response.status_code != 401, (
            f"Authenticated request returned 401 — middleware rejected a valid Bearer token."
        )
