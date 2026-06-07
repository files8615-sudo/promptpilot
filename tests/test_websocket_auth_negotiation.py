from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY, generate_latest
from starlette.websockets import WebSocketDisconnect
from starlette.datastructures import Headers, QueryParams

import api as api_module
import services.websocket_auth as websocket_auth
from api import app


ORIGIN_HEADERS = {"origin": "http://localhost:3000"}


def _origin_headers() -> dict[str, str]:
    return dict(ORIGIN_HEADERS)


@pytest.fixture(autouse=True)
def _reset_ws_auth_state(monkeypatch: pytest.MonkeyPatch):
    websocket_auth._LOCAL_REPLAY_CACHE.clear()
    monkeypatch.setattr("shared_state.get_cache_redis_client", lambda: None)


@pytest.fixture
def client():
    test_client = TestClient(app)
    try:
        yield test_client
    finally:
        test_client.close()


@pytest.fixture
def analytics_auth(monkeypatch: pytest.MonkeyPatch):
    async def _verify_token(token: str):
        return {"sub": f"user-{token}"}

    monkeypatch.setattr(api_module, "verify_token", _verify_token)


def _accepted_subprotocol(ws) -> str | None:
    return getattr(ws, "accepted_subprotocol", None) or getattr(ws, "subprotocol", None)


def _connect_expect_disconnect(client: TestClient, path: str, **kwargs) -> WebSocketDisconnect:
    session = client.websocket_connect(path, **kwargs)
    try:
        with session as ws:
            try:
                ws.receive_text()
            except WebSocketDisconnect as exc:
                return exc
    except WebSocketDisconnect as exc:
        return exc
    raise AssertionError("websocket connection was not rejected")


def test_chrome_websocket_two_protocol_auth_echoes_offered_selector(
    client: TestClient,
    analytics_auth,
):
    with client.websocket_connect(
        "/ws/analytics",
        headers=_origin_headers(),
        subprotocols=["auth.bearer", "auth.token.chrome-token"],
    ) as ws:
        assert _accepted_subprotocol(ws) == "auth.bearer"
        frame = ws.receive_json()
        assert frame["type"] == "ping"


def test_firefox_websocket_legacy_protocol_echoes_exact_offered_value():
    offered = "auth.bearer.firefox-token"

    class _WebSocket:
        headers = Headers({"sec-websocket-protocol": offered})
        query_params = QueryParams("")

    negotiation = websocket_auth.negotiate_websocket_auth(_WebSocket())

    assert negotiation.token == "firefox-token"
    assert negotiation.selected_subprotocol == offered
    assert negotiation.selected_subprotocol in negotiation.offered_protocols


def test_vscode_extension_websocket_protocol_pair_is_accepted(
    client: TestClient,
    analytics_auth,
):
    with client.websocket_connect(
        "/ws/analytics",
        headers=_origin_headers(),
        subprotocols=["auth.bearer", "auth.token.vscode-token"],
    ) as ws:
        assert _accepted_subprotocol(ws) == "auth.bearer"


def test_reconnect_storm_allows_reuse_of_token_without_nonce(
    client: TestClient,
    analytics_auth,
):
    for idx in range(8):
        with client.websocket_connect(
            "/ws/analytics",
            headers=_origin_headers(),
            subprotocols=["auth.bearer", "auth.token.reconnect-token"],
        ) as ws:
            assert _accepted_subprotocol(ws) == "auth.bearer"
            assert ws.receive_json()["type"] == "ping"


def test_invalid_token_protocol_without_selector_is_rejected(
    client: TestClient,
    analytics_auth,
):
    exc = _connect_expect_disconnect(
        client,
        "/ws/analytics",
        headers=_origin_headers(),
        subprotocols=["auth.token.orphan-token"],
    )

    assert exc.code == 1008


def test_missing_token_is_rejected(
    client: TestClient,
    analytics_auth,
):
    exc = _connect_expect_disconnect(
        client,
        "/ws/analytics",
        headers=_origin_headers(),
        subprotocols=[],
    )

    assert exc.code == 1008


def test_websocket_auth_nonce_replay_is_rejected(
    client: TestClient,
    analytics_auth,
):
    protocols = ["auth.bearer", "auth.token.replay-token", "auth.nonce.same-nonce"]

    with client.websocket_connect(
        "/ws/analytics",
        headers=_origin_headers(),
        subprotocols=protocols,
    ) as ws:
        assert _accepted_subprotocol(ws) == "auth.bearer"

    exc = _connect_expect_disconnect(
        client,
        "/ws/analytics",
        headers=_origin_headers(),
        subprotocols=protocols,
    )

    assert exc.code == 1008


def test_rfc6455_selected_protocol_is_always_one_of_client_offers(
    client: TestClient,
    analytics_auth,
):
    integration_offers = [
        ["auth.bearer", "auth.token.chrome-rfc-token"],
        ["auth.bearer", "auth.token.extension-rfc-token", "auth.nonce.fresh"],
    ]

    for offered in integration_offers:
        with client.websocket_connect(
            "/ws/analytics",
            headers=_origin_headers(),
            subprotocols=offered,
        ) as ws:
            selected = _accepted_subprotocol(ws)
            assert selected in offered


def test_event_gateway_negotiates_auth_before_connected_frame(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    async def _subject_from_token(token: str):
        return "subject-123"

    async def _pre_execution_policy(subject, payload, requested_org_id):
        return SimpleNamespace(org_id="org-123"), 123, "normal"

    class _FakeRedis:
        def pubsub(self):
            return _FakePubSub()

        async def xread(self, *args, **kwargs):
            return []

    class _FakePubSub:
        async def subscribe(self, channel):
            self.channel = channel

        async def listen(self):
            while True:
                await asyncio.sleep(3600)
                yield {}

        async def unsubscribe(self, channel):
            return None

        async def aclose(self):
            return None

    monkeypatch.setattr("routers.prompts._auth._subject_from_token", _subject_from_token)
    monkeypatch.setattr(
        "services.policy_engine.ExecutionPolicyEngine.pre_execution_policy",
        _pre_execution_policy,
    )
    monkeypatch.setattr("routers.events_gateway.get_queue_redis_client", lambda: _FakeRedis())

    with client.websocket_connect(
        "/ws/events?last_event_id=0-0",
        subprotocols=["auth.bearer", "auth.token.event-token"],
    ) as ws:
        assert _accepted_subprotocol(ws) == "auth.bearer"
        frame = ws.receive_json()
        assert frame["type"] == "connected"
        assert frame["tenant_id"] == "org-123"
        assert frame["trace_id"]


def test_websocket_auth_telemetry_metrics_are_registered():
    metrics_text = generate_latest(REGISTRY).decode("utf-8")

    assert "ws_auth_attempts_total" in metrics_text
    assert "ws_subprotocol_negotiations_total" in metrics_text
    assert "ws_auth_replay_rejections_total" in metrics_text
    assert "ws_protocol_errors_total" in metrics_text
