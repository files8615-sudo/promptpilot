from __future__ import annotations

from collections import Counter
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import api as api_module
import routers.billing as billing_module
import shared_state
from api import app
from scripts.validate_billing_route_topology import (
    EXPECTED_CANONICAL,
    EXPECTED_LEGACY_COMPAT,
    billing_route_entries,
    validate_billing_topology,
)


class _FakeScalarResult:
    def all(self):
        return [
            SimpleNamespace(
                id=1,
                code="free",
                name="Free",
                price_inr=Decimal("0.00"),
                monthly_prompt_limit=100,
                max_workspaces=1,
                active=True,
            )
        ]


class _FakeResult:
    def scalars(self):
        return _FakeScalarResult()


class _FakeDB:
    async def execute(self, statement):
        return _FakeResult()


@pytest.fixture(autouse=True)
def _clean_app_state():
    original_overrides = dict(app.dependency_overrides)
    original_disabled = set(shared_state.disabled_entities)
    app.dependency_overrides.clear()
    shared_state.disabled_entities.clear()
    try:
        yield
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
        shared_state.disabled_entities.clear()
        shared_state.disabled_entities.update(original_disabled)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def billing_db_override():
    async def _override_get_db():
        yield _FakeDB()

    app.dependency_overrides[billing_module.get_db] = _override_get_db


def _route_keys(prefixes: tuple[str, ...]) -> list[tuple[str, str]]:
    keys: list[tuple[str, str]] = []
    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.path.startswith(prefixes):
            continue
        for method in route.methods or set():
            if method not in {"HEAD", "OPTIONS"}:
                keys.append((route.path, method))
    return keys


def test_billing_route_collision_validation_has_no_duplicates():
    counts = Counter(_route_keys(("/api/billing", "/billing")))
    assert [key for key, count in counts.items() if count > 1] == []


def test_billing_route_uniqueness_validator_passes():
    assert validate_billing_topology() == []


def test_canonical_billing_route_snapshot():
    canonical = {
        (entry.path, entry.method)
        for entry in billing_route_entries()
        if entry.path.startswith("/api/billing")
    }
    assert canonical == EXPECTED_CANONICAL


def test_openapi_contains_only_canonical_billing_paths():
    paths = app.openapi()["paths"]
    billing_paths = {
        path: sorted(method.upper() for method in methods)
        for path, methods in paths.items()
        if path.startswith("/api/billing") or path.startswith("/billing")
    }

    assert billing_paths == {
        "/api/billing/checkout-session": ["POST"],
        "/api/billing/plans": ["GET"],
        "/api/billing/reconcile": ["POST"],
        "/api/billing/webhook/razorpay": ["POST"],
        "/api/billing/webhook/stripe": ["POST"],
    }


def test_billing_middleware_chain_executes_for_canonical_route(
    client: TestClient,
    billing_db_override,
    monkeypatch: pytest.MonkeyPatch,
):
    calls: list[dict] = []

    def _record_http_request(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(api_module, "record_http_request", _record_http_request)

    response = client.get("/api/billing/plans")

    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-trace-id"]
    assert calls[-1]["endpoint"] == "/api/billing/plans"
    assert calls[-1]["method"] == "GET"


def test_billing_kill_switch_blocks_mutating_billing_routes(client: TestClient):
    shared_state.disabled_entities.add("user-123")

    response = client.post(
        "/api/billing/checkout-session",
        json={"plan_code": "pro"},
        headers={"X-User-ID": "user-123"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Billing temporarily disabled for this entity"


def test_billing_kill_switch_preserves_public_plans_route(
    client: TestClient,
    billing_db_override,
):
    shared_state.disabled_entities.add("user-123")

    response = client.get("/api/billing/plans", headers={"X-User-ID": "user-123"})

    assert response.status_code == 200
    assert response.json()["plans"][0]["code"] == "free"


def test_v1_billing_returns_revised_plan_catalog(
    client: TestClient,
    billing_db_override,
):
    response = client.get("/v1/billing")

    assert response.status_code == 200
    plans = response.json()["plans"]
    assert [plan["code"] for plan in plans] == ["free", "starter", "pro", "team"]
    assert plans[1]["price_usd"] == 3.0
    assert plans[1]["display_price_inr"] == "INR 249/mo"
    assert plans[3]["limits"]["team_seat_limit"] == 5


def test_legacy_billing_plans_redirect_is_hidden_compatibility_route(client: TestClient):
    legacy = {
        (entry.path, entry.method)
        for entry in billing_route_entries()
        if entry.path.startswith("/billing")
    }

    response = client.get("/billing/plans", follow_redirects=False)

    assert legacy == EXPECTED_LEGACY_COMPAT
    assert response.status_code == 308
    assert response.headers["location"] == "/api/billing/plans"
    assert "/billing/plans" not in app.openapi()["paths"]


def test_legacy_billing_metrics_are_normalized(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    calls: list[dict] = []

    def _record_http_request(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(api_module, "record_http_request", _record_http_request)

    response = client.get("/billing/plans", follow_redirects=False)

    assert response.status_code == 308
    assert api_module._normalize_metrics_path("/billing/plans") == "/api/billing/plans"
    assert calls[-1]["endpoint"] == "/api/billing/plans"
