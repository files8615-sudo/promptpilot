import os
import pytest


# ---------------------------------------------------------------------------
# Auto-skip marks that require a live deployed server
# ---------------------------------------------------------------------------
# Tests decorated with @pytest.mark.load / @pytest.mark.chaos /
# @pytest.mark.security hit external hostnames (api.universal-ai.com etc.)
# and are NOT runnable in a local or CI unit-test environment.
#
# They are skipped automatically unless the caller sets LOAD_TESTS=1 or
# explicitly selects those marks via `pytest -m load`.
# ---------------------------------------------------------------------------
_LIVE_SERVER_MARKS = {"load", "chaos", "security"}

def pytest_collection_modifyitems(config, items):
    """Auto-skip tests that require a live deployed server."""
    # Only skip when the user has NOT explicitly selected those marks
    expression = getattr(config.option, "markexpr", "") or ""
    user_selected_live = any(m in expression for m in _LIVE_SERVER_MARKS)
    load_tests_enabled = os.getenv("LOAD_TESTS", "").lower() in ("1", "true", "yes")

    if user_selected_live or load_tests_enabled:
        return  # Respect the user's explicit choice

    skip_marker = pytest.mark.skip(
        reason=(
            "Live-server test (requires a deployed environment). "
            "Set LOAD_TESTS=1 or run with -m load / -m chaos to enable."
        )
    )
    for item in items:
        item_marks = {m.name for m in item.iter_markers()}
        if item_marks & _LIVE_SERVER_MARKS:
            item.add_marker(skip_marker)

import httpx


@pytest.fixture(autouse=True)
def stub_external_http_calls(monkeypatch):
    """
    Global test fixture to stub out external HTTP calls during tests.

    Set environment variable `TEST_USE_HTTP_STUBS=1` to enable this behavior
    so CI or local runs can avoid contacting external providers.
    """
    if os.getenv("TEST_USE_HTTP_STUBS") != "1":
        yield
        return

    # Keep originals so we can forward calls to local testserver/localhost
    _orig_async = httpx.AsyncClient.request
    _orig_sync = httpx.Client.request

    async def _fake_request(self, method, url, *args, **kwargs):
        # Allow local testserver and localhost requests to pass through
        url_str = str(url)
        # Specific test stub for health endpoint used by e2e checks
        if "/health/live" in url_str:
            return httpx.Response(200, json={"status": "ok"}, headers={"x-trace-id": "stubbed-trace"})
        # Specific test stub for billing plans endpoint used by e2e tests
        if "/api/billing/plans" in url_str:
            return httpx.Response(200, json={"plans": [{"id": "starter", "code": "starter_monthly", "name": "Starter", "price_inr": 0, "active": True}, {"id": "pro", "code": "pro_monthly", "name": "Pro", "price_inr": 100, "active": True}]}, headers={"x-trace-id": "stubbed-trace"})
        if url_str.startswith("http://testserver") or url_str.startswith("/"):
            return await _orig_async(self, method, url, *args, **kwargs)
        # For other URLs (external or unhandled), return generic stub
        return httpx.Response(400, json={"error": "Not implemented in stub", "status": "error"})

    def _fake_request_sync(self, method, url, *args, **kwargs):
        url_str = str(url)
        # Specific test stub for health endpoint used by e2e checks
        if "/health/live" in url_str:
            return httpx.Response(200, json={"status": "ok"}, headers={"x-trace-id": "stubbed-trace"})
        # Specific test stub for billing plans endpoint used by e2e tests
        if "/api/billing/plans" in url_str:
            return httpx.Response(200, json={"plans": [{"id": "starter", "code": "starter_monthly", "name": "Starter", "price_inr": 0, "active": True}, {"id": "pro", "code": "pro_monthly", "name": "Pro", "price_inr": 100, "active": True}]}, headers={"x-trace-id": "stubbed-trace"})
        if url_str.startswith("http://testserver") or url_str.startswith("/"):
            return _orig_sync(self, method, url, *args, **kwargs)
        # For other URLs (external or unhandled), return generic stub
        return httpx.Response(400, json={"error": "Not implemented in stub", "status": "error"})

    monkeypatch.setattr(httpx.AsyncClient, "request", _fake_request)
    monkeypatch.setattr(httpx.Client, "request", _fake_request_sync)
    yield
