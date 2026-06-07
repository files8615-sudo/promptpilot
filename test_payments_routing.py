from __future__ import annotations

from collections import Counter
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from api import app
import routers.billing as billing_module
import routers.payments as payments_module
import services.authz as authz_module
import services.payments.razorpay.razorpay_service as razorpay_service_module
import services.payments.stripe.stripe_service as stripe_service_module
import middleware.tenant as tenant_middleware_module


client = TestClient(app)

EXPECTED_PAYMENT_PATHS = {
    "/api/payments/analytics": {"get"},
    "/api/payments/checkout": {"post"},
    "/api/payments/health": {"get"},
    "/api/payments/portal": {"get"},
    "/api/payments/reconcile/{payment_id}": {"post"},
    "/api/payments/reconcile/run": {"post"},
    "/api/payments/refund": {"post"},
    "/api/payments/webhook/razorpay": {"post"},
    "/api/payments/webhook/stripe": {"post"},
}


class _DummyDB:
    def __init__(self) -> None:
        self.commit_calls = 0

    async def commit(self) -> None:
        self.commit_calls += 1


@pytest.fixture(autouse=True)
def _restore_dependency_overrides():
    original = dict(app.dependency_overrides)
    app.dependency_overrides.clear()
    try:
        yield
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


@pytest.fixture(autouse=True)
def _stub_tenant_resolution(monkeypatch: pytest.MonkeyPatch):
    async def _fake_get_tenant_from_request(authorization_header: str = None, api_key: str = None, tenant_header: str = None):
        return "tenant-123"

    monkeypatch.setattr(tenant_middleware_module, "get_tenant_from_request", _fake_get_tenant_from_request)
    yield


def _payment_routes() -> list[APIRoute]:
    return [route for route in app.routes if isinstance(route, APIRoute) and route.path.startswith("/api/payments")]


def _route_method_map() -> dict[str, set[str]]:
    route_map: dict[str, set[str]] = {}
    for route in _payment_routes():
        route_map.setdefault(route.path, set()).update({method.lower() for method in route.methods or set()})
    return route_map


def test_payments_router_mounted():
    response = client.get("/api/payments/health")
    assert response.status_code in {200, 502, 503}


def test_existing_billing_routes_are_preserved():
    response = client.get("/api/billing/plans")
    assert response.status_code == 200


def test_payment_route_map_is_consistent():
    route_map = _route_method_map()
    assert route_map == EXPECTED_PAYMENT_PATHS


def test_no_duplicate_payment_route_conflicts():
    collisions = Counter(
        (route.path, method.lower())
        for route in _payment_routes()
        for method in route.methods or set()
    )
    assert [key for key, count in collisions.items() if count > 1] == []


def test_route_snapshot_matches_payment_surface():
    snapshot = {
        path: sorted(methods)
        for path, methods in EXPECTED_PAYMENT_PATHS.items()
    }

    actual = {
        path: sorted(method.lower() for method in methods)
        for path, methods in _route_method_map().items()
    }

    assert actual == snapshot


def test_cors_preflight_allows_payments_webhooks():
    response = client.options(
        "/api/payments/webhook/stripe",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
        },
    )

    assert response.status_code in {200, 204}
    assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"


def test_refund_route_is_callable_when_admin_and_orchestrator_are_mocked(monkeypatch: pytest.MonkeyPatch):
    dummy_db = _DummyDB()

    async def _override_get_db():
        yield dummy_db

    class _FakeOrchestrator:
        async def issue_refund(self, **kwargs):
            assert kwargs["provider_payment_id"] == "pay_123"
            return SimpleNamespace(
                success=True,
                refund_id="rf_123",
                amount=Decimal("12.34"),
                energy_debited=7,
                error=None,
            )

    async def _fake_membership(db, current_user_id):
        return SimpleNamespace(role="admin")

    app.dependency_overrides[payments_module.get_db] = _override_get_db
    app.dependency_overrides[payments_module.get_current_user_id] = lambda: 123
    monkeypatch.setattr(authz_module, "get_org_membership", _fake_membership)
    monkeypatch.setattr(payments_module, "get_payment_orchestrator", lambda: _FakeOrchestrator())

    response = client.post(
        "/api/payments/refund",
        json={
            "provider_payment_id": "pay_123",
            "amount": 12.34,
            "reason": "customer_request",
        },
        headers={
            "X-Tenant-ID": "tenant-123",
            "X-User-ID": "123",
            "Idempotency-Key": "refund-123",
        },
    )

    assert response.status_code == 200
    assert response.json()["refund_id"] == "rf_123"
    assert dummy_db.commit_calls == 1


def test_stripe_webhook_replay_is_rejected(monkeypatch: pytest.MonkeyPatch):
    dummy_db = _DummyDB()
    lock_state = {"seen": set()}

    async def _override_get_db():
        yield dummy_db

    class _FakeLock:
        def __init__(self) -> None:
            self.status = "processing"

    class _FakeGateway:
        async def verify_webhook(self, payload: bytes, headers: dict):
            return True, "evt_stripe_123"

    class _FakeProcessor:
        async def process(self, db, event, event_id):
            return {"processed": True, "event_id": event_id, "event_type": event.get("type")}

    async def _fake_lock(db, provider: str, event_id: str):
        assert provider == "stripe"
        if event_id in lock_state["seen"]:
            raise HTTPException(status_code=409, detail="Replay detected")
        lock_state["seen"].add(event_id)
        return _FakeLock()

    app.dependency_overrides[payments_module.get_db] = _override_get_db
    monkeypatch.setattr(stripe_service_module, "StripeGateway", lambda: _FakeGateway())
    monkeypatch.setattr(payments_module, "StripeWebhookProcessor", _FakeProcessor)
    monkeypatch.setattr(billing_module, "_acquire_webhook_lock", _fake_lock)

    payload = {
        "id": "evt_stripe_123",
        "type": "checkout.session.completed",
        "data": {"object": {"metadata": {"user_id": "u_1", "plan_code": "pro"}}},
    }

    headers = {
        "X-Tenant-ID": "tenant-123",
        "X-User-ID": "123",
        "Idempotency-Key": "stripe-webhook-123",
    }
    first = client.post("/api/payments/webhook/stripe", json=payload, headers=headers)
    second = client.post("/api/payments/webhook/stripe", json=payload, headers=headers)

    assert first.status_code == 200
    assert first.json()["provider"] == "stripe"
    assert second.status_code == 409
    assert dummy_db.commit_calls == 1


def test_razorpay_webhook_replay_is_rejected(monkeypatch: pytest.MonkeyPatch):
    dummy_db = _DummyDB()
    lock_state = {"seen": set()}

    async def _override_get_db():
        yield dummy_db

    class _FakeLock:
        def __init__(self) -> None:
            self.status = "processing"

    class _FakeGateway:
        async def verify_webhook(self, payload: bytes, headers: dict):
            return True, "evt_razorpay_123"

    class _FakeProcessor:
        async def process(self, db, event, event_id):
            return {"processed": True, "event_id": event_id, "event_type": event.get("event")}

    async def _fake_lock(db, provider: str, event_id: str):
        assert provider == "razorpay"
        if event_id in lock_state["seen"]:
            raise HTTPException(status_code=409, detail="Replay detected")
        lock_state["seen"].add(event_id)
        return _FakeLock()

    app.dependency_overrides[payments_module.get_db] = _override_get_db
    monkeypatch.setattr(razorpay_service_module, "RazorpayGateway", lambda: _FakeGateway())
    monkeypatch.setattr(payments_module, "RazorpayWebhookProcessor", _FakeProcessor)
    monkeypatch.setattr(billing_module, "_acquire_webhook_lock", _fake_lock)

    payload = {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_razorpay_123",
                    "notes": {"user_id": "u_1", "plan_code": "pro"},
                }
            }
        },
    }

    headers = {
        "X-Tenant-ID": "tenant-123",
        "X-User-ID": "123",
        "Idempotency-Key": "razorpay-webhook-123",
    }
    first = client.post("/api/payments/webhook/razorpay", json=payload, headers=headers)
    second = client.post("/api/payments/webhook/razorpay", json=payload, headers=headers)

    assert first.status_code == 200
    assert first.json()["provider"] == "razorpay"
    assert second.status_code == 409
    assert dummy_db.commit_calls == 1


if __name__ == "__main__":
    pytest.main(["-v", __file__])
