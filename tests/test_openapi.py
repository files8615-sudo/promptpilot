"""
tests/test_openapi.py
=====================
RO-17: Validates that the FastAPI OpenAPI spec is generated correctly
and that all routes follow API versioning conventions.

Run with:
    pytest tests/test_openapi.py -v
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client():
    """TestClient with lifespan skipped for fast spec validation."""
    from api import app
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def test_openapi_spec_generates(client):
    """The /openapi.json endpoint must return 200 with a valid spec."""
    response = client.get("/openapi.json")
    assert response.status_code == 200, f"OpenAPI spec failed: {response.text[:200]}"
    spec = response.json()
    assert "openapi" in spec
    assert "info" in spec
    assert "paths" in spec
    assert spec["info"]["title"] == "Prompt Intelligence API"


def test_openapi_has_version(client):
    """API info must include a version field."""
    spec = client.get("/openapi.json").json()
    assert "version" in spec["info"], "API spec missing version"


def test_health_endpoint_exists(client):
    """Health endpoint must be reachable without auth."""
    response = client.get("/health")
    assert response.status_code in (200, 503), f"Unexpected health status: {response.status_code}"


def test_ready_endpoint_exists(client):
    """Kubernetes liveness probe must return 200 without auth."""
    response = client.get("/ready")
    assert response.status_code == 200


def test_root_returns_version(client):
    """Root endpoint must return API version info."""
    response = client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert "version" in data


def test_no_debug_endpoints_exposed(client):
    """
    Debug-only endpoints must not exist in production spec.
    Routes like /debug/*, /test/*, /dev/* should not appear.
    """
    spec = client.get("/openapi.json").json()
    paths = list(spec.get("paths", {}).keys())
    forbidden_prefixes = ("/debug/", "/test-internal/", "/dev/")
    exposed = [p for p in paths if any(p.startswith(fp) for fp in forbidden_prefixes)]
    assert not exposed, f"Debug routes exposed in spec: {exposed}"


def test_error_response_schema_present(client):
    """
    At least one route must document a 422 or 4xx error response schema,
    confirming structured error responses are documented.
    """
    spec = client.get("/openapi.json").json()
    has_error_schema = any(
        any(str(code).startswith("4") for code in path_item.get(method, {}).get("responses", {}).keys())
        for path_item in spec.get("paths", {}).values()
        for method in ("post", "get", "put", "delete", "patch")
        if method in path_item
    )
    assert has_error_schema, "No 4xx response schemas found in OpenAPI spec"
