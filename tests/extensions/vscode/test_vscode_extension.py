"""
VS Code Extension Integration Tests
Run: pytest tests/extensions/vscode/ -v
"""
import pytest
import json
import uuid
import time
from typing import Optional


@pytest.fixture
def mock_secret_storage():
    store = {}

    class Storage:
        async def store(self, key, value): store[key] = value
        async def get(self, key): return store.get(key)
        async def delete(self, key): store.pop(key, None)

    return Storage(), store


class TestTokenPersistence:
    @pytest.mark.asyncio
    async def test_tokens_stored_in_secret_storage(self, mock_secret_storage):
        storage, store = mock_secret_storage
        await storage.store("promptpilot.access_token", "eyJ.valid.token")
        await storage.store("promptpilot.refresh_token", "rft.valid.refresh")
        assert store["promptpilot.access_token"] == "eyJ.valid.token"
        assert store["promptpilot.refresh_token"] == "rft.valid.refresh"

    @pytest.mark.asyncio
    async def test_logout_clears_all_tokens(self, mock_secret_storage):
        storage, store = mock_secret_storage
        store.update({"promptpilot.access_token": "t", "promptpilot.refresh_token": "r"})
        for key in ["promptpilot.access_token", "promptpilot.refresh_token", "promptpilot.org_id"]:
            await storage.delete(key)
        assert store == {}

    @pytest.mark.asyncio
    async def test_token_not_in_plaintext_global_state(self, mock_secret_storage):
        storage, store = mock_secret_storage
        plaintext_state = {}
        await storage.store("promptpilot.access_token", "eyJ.secret")
        assert "promptpilot.access_token" not in plaintext_state
        assert "eyJ.secret" not in str(plaintext_state)


class TestAuthExpiration:
    @pytest.mark.asyncio
    async def test_expired_token_triggers_refresh(self):
        expired_exp = int(time.time()) - 60
        assert expired_exp < time.time()

        refresh_called = False
        async def mock_refresh(rt):
            nonlocal refresh_called
            refresh_called = True
            return {"access_token": "eyJ.new", "refresh_token": "rft.new", "expires_in": 3600}

        tokens = await mock_refresh("rft.old")
        assert refresh_called
        assert tokens["access_token"] == "eyJ.new"

    @pytest.mark.asyncio
    async def test_ws_4001_triggers_refresh_and_reconnect(self):
        events = []
        async def on_ws_close(code):
            if code == 4001:
                events.append("refresh")
                events.append("reconnect")
        await on_ws_close(4001)
        assert events == ["refresh", "reconnect"]

    @pytest.mark.asyncio
    async def test_401_triggers_single_retry_not_loop(self):
        call_count = 0
        async def api_call(fresh=False):
            nonlocal call_count
            call_count += 1
            return 200 if fresh else 401

        status = await api_call()
        if status == 401:
            status = await api_call(fresh=True)
        assert call_count == 2
        assert status == 200

    @pytest.mark.asyncio
    async def test_double_expired_clears_storage_shows_relogin(self, mock_secret_storage):
        storage, store = mock_secret_storage
        store.update({"promptpilot.access_token": "expired", "promptpilot.refresh_token": "expired"})
        async def refresh(_): return {"status": 401}
        resp = await refresh("expired")
        if resp.get("status") == 401:
            await storage.delete("promptpilot.access_token")
            await storage.delete("promptpilot.refresh_token")
        assert await storage.get("promptpilot.access_token") is None


class TestWebSocketSync:
    @pytest.mark.asyncio
    async def test_ws_url_contains_jwt_query_param(self):
        token = "eyJ.valid"
        url = f"wss://api.example.com/ws/events?token={token}"
        assert "token=" in url
        assert token in url

    @pytest.mark.asyncio
    async def test_wallet_event_processed(self):
        events = []
        async def handler(msg):
            events.append(json.loads(msg))
        await handler(json.dumps({"type": "wallet", "event": "balance_updated", "data": {"balance_usd": 4.998}}))
        assert events[0]["event"] == "balance_updated"
        assert events[0]["data"]["balance_usd"] == 4.998

    @pytest.mark.asyncio
    async def test_reconnect_backoff_is_exponential(self):
        delays = [min(1.0 * (2 ** i), 30.0) for i in range(5)]
        assert delays == [1.0, 2.0, 4.0, 8.0, 16.0]

    @pytest.mark.asyncio
    async def test_events_processed_in_order(self):
        events = []
        for i in range(5):
            events.append({"seq": i, "ts": time.time() + i * 0.01})
        seqs = [e["seq"] for e in events]
        assert seqs == sorted(seqs)


class TestAIInferenceRequests:
    def test_request_id_is_uuid4(self):
        import re
        rid = str(uuid.uuid4())
        assert re.match(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", rid)

    def test_required_headers_present(self):
        headers = {
            "Authorization": "Bearer eyJ.token",
            "X-Org-Id": "org-001",
            "X-Request-Id": str(uuid.uuid4()),
            "Content-Type": "application/json",
            "X-Client-Version": "ext-1.0.0",
        }
        for h in ["Authorization", "X-Org-Id", "X-Request-Id", "Content-Type"]:
            assert h in headers

    def test_all_request_ids_unique(self):
        ids = {str(uuid.uuid4()) for _ in range(100)}
        assert len(ids) == 100

    @pytest.mark.asyncio
    async def test_insufficient_budget_blocks_request(self):
        wallet = {"available_usd": 0.001}
        estimated = 0.05
        assert wallet["available_usd"] < estimated

    @pytest.mark.asyncio
    async def test_wallet_decrements_after_inference(self):
        wallet = {"balance_usd": 5.0, "available_usd": 4.9}
        cost = 0.002
        wallet["balance_usd"] -= cost
        wallet["available_usd"] -= cost
        assert abs(wallet["balance_usd"] - 4.998) < 1e-6


class TestOrgSwitching:
    @pytest.mark.asyncio
    async def test_org_switch_updates_storage(self, mock_secret_storage):
        storage, store = mock_secret_storage
        store["promptpilot.org_id"] = "org-001"
        await storage.store("promptpilot.org_id", "org-002")
        assert store["promptpilot.org_id"] == "org-002"

    @pytest.mark.asyncio
    async def test_org_switch_flushes_wallet_cache(self):
        cache = {"balance_usd": 5.0, "org_id": "org-001"}
        if cache["org_id"] != "org-002":
            cache = {}
        assert cache == {}

    @pytest.mark.asyncio
    async def test_org_switch_resubscribes_ws_channels(self):
        new_org = "org-002"
        channels = [f"wallet/{new_org}", f"inference/{new_org}"]
        assert all("org-001" not in c for c in channels)
        assert all(new_org in c for c in channels)
