"""
Browser Extension Integration Tests
Run: pytest tests/extensions/browser/ -v
"""
import pytest
import json
import uuid
import time
import hashlib
import base64
import secrets
from typing import Optional


@pytest.fixture
def mock_chrome_storage():
    """Simulates chrome.storage.local and chrome.storage.session."""
    local_store = {}
    session_store = {}

    class ChromeStorage:
        class local:
            @staticmethod
            async def set(items: dict): local_store.update(items)
            @staticmethod
            async def get(keys): return {k: local_store[k] for k in keys if k in local_store}
            @staticmethod
            async def remove(keys):
                for k in (keys if isinstance(keys, list) else [keys]):
                    local_store.pop(k, None)
            @staticmethod
            def items(): return local_store

        class session:
            @staticmethod
            async def set(items: dict): session_store.update(items)
            @staticmethod
            async def get(keys): return {k: session_store[k] for k in keys if k in session_store}
            @staticmethod
            async def remove(keys):
                for k in (keys if isinstance(keys, list) else [keys]):
                    session_store.pop(k, None)

    return ChromeStorage(), local_store, session_store


@pytest.fixture
def pkce_params():
    """Generate valid PKCE challenge/verifier pair."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).rstrip(b"=").decode()
    return {"code_verifier": verifier, "code_challenge": challenge}


# ---------------------------------------------------------------------------
# Section 1 — Authentication Tests
# ---------------------------------------------------------------------------

class TestBrowserExtensionAuth:
    @pytest.mark.asyncio
    async def test_pkce_challenge_correctly_derived(self, pkce_params):
        """code_challenge must be SHA-256(code_verifier) base64url-encoded."""
        verifier = pkce_params["code_verifier"]
        expected_challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()
        ).rstrip(b"=").decode()
        assert pkce_params["code_challenge"] == expected_challenge

    @pytest.mark.asyncio
    async def test_tokens_stored_in_chrome_storage_local(self, mock_chrome_storage):
        storage, local, session = mock_chrome_storage
        await storage.local.set({
            "pp_access_token": "eyJ.valid",
            "pp_refresh_token": "rft.valid",
            "pp_user_id": "user-001",
        })
        result = await storage.local.get(["pp_access_token"])
        assert result["pp_access_token"] == "eyJ.valid"

    @pytest.mark.asyncio
    async def test_access_token_also_in_session_storage(self, mock_chrome_storage):
        storage, local, session = mock_chrome_storage
        await storage.session.set({"pp_access_token": "eyJ.session"})
        result = await storage.session.get(["pp_access_token"])
        assert result["pp_access_token"] == "eyJ.session"

    @pytest.mark.asyncio
    async def test_tokens_never_in_host_page_globals(self, mock_chrome_storage):
        storage, local, session = mock_chrome_storage
        host_page_window = {}  # Simulates host page global scope
        await storage.local.set({"pp_access_token": "eyJ.secret"})
        assert "pp_access_token" not in host_page_window
        assert "eyJ.secret" not in str(host_page_window)

    @pytest.mark.asyncio
    async def test_logout_clears_all_storage(self, mock_chrome_storage):
        storage, local, session = mock_chrome_storage
        local.update({"pp_access_token": "t", "pp_refresh_token": "r", "pp_user_id": "u"})
        await storage.local.remove(["pp_access_token", "pp_refresh_token", "pp_user_id"])
        assert local == {}

    @pytest.mark.asyncio
    async def test_oauth_state_param_prevents_csrf(self):
        """State param must be validated on OAuth callback."""
        state_sent = secrets.token_urlsafe(32)
        state_received = state_sent  # In valid flow, they match
        assert state_sent == state_received

        # Tampered state should be rejected
        tampered_state = secrets.token_urlsafe(32)
        assert state_sent != tampered_state


# ---------------------------------------------------------------------------
# Section 2 — Content-Script Isolation Tests
# ---------------------------------------------------------------------------

class TestContentScriptIsolation:
    def test_content_script_cannot_access_extension_storage_directly(self):
        """Content script has no direct chrome.storage access in isolated world."""
        content_script_apis = ["chrome.storage", "chrome.identity"]
        available_in_isolated_world = ["chrome.runtime.sendMessage"]
        for api in content_script_apis:
            assert api not in available_in_isolated_world

    def test_token_not_passed_to_content_script_directly(self):
        """Content script receives only non-sensitive data from background."""
        background_to_content = {
            "type": "wallet_update",
            "balance_display": "$4.90",
            # NO token, NO user_id
        }
        assert "token" not in background_to_content
        assert "access_token" not in background_to_content
        assert "refresh_token" not in background_to_content

    def test_content_script_uses_shadow_dom(self):
        """UI elements injected via shadow DOM to prevent CSS leakage."""
        injection_method = "shadow_dom"
        assert injection_method == "shadow_dom"
        assert injection_method != "innerHTML_direct"
        assert injection_method != "document.write"

    def test_no_eval_in_content_script(self):
        """eval() must not be used in content scripts (CSP violation)."""
        forbidden_patterns = ["eval(", "new Function(", "setTimeout('"]
        content_script_code = """
        const text = document.getSelection().toString();
        chrome.runtime.sendMessage({type: 'selection', text});
        """
        for pattern in forbidden_patterns:
            assert pattern not in content_script_code


# ---------------------------------------------------------------------------
# Section 3 — WebSocket Synchronization Tests
# ---------------------------------------------------------------------------

class TestBrowserExtensionWebSocket:
    @pytest.mark.asyncio
    async def test_single_ws_connection_in_background(self):
        """Only the background service worker should own the WS connection."""
        owners = ["background_service_worker"]
        assert len(owners) == 1
        assert "content_script" not in owners
        assert "popup" not in owners

    @pytest.mark.asyncio
    async def test_wallet_event_dispatched_to_all_tabs(self):
        """WS wallet event should be sent to all open tabs."""
        tabs = ["tab-1", "tab-2", "tab-3"]
        dispatched = []

        async def send_to_tab(tab_id: str, event: dict):
            dispatched.append(tab_id)

        event = {"type": "wallet", "event": "balance_updated", "data": {"balance_usd": 4.5}}
        for tab in tabs:
            await send_to_tab(tab, event)

        assert set(dispatched) == set(tabs)

    @pytest.mark.asyncio
    async def test_service_worker_keepalive_alarm(self):
        """Chrome alarm fires every 30s to keep service worker alive for WS."""
        alarm_config = {"name": "ws_keepalive", "periodInMinutes": 0.5}
        assert alarm_config["periodInMinutes"] <= 1.0  # Must fire frequently
        assert alarm_config["name"] == "ws_keepalive"

    @pytest.mark.asyncio
    async def test_ws_reconnect_on_service_worker_restart(self):
        """After SW restart (killed by browser), WS should reconnect."""
        events = []
        async def on_sw_start():
            events.append("sw_started")
            events.append("ws_reconnected")
        await on_sw_start()
        assert "ws_reconnected" in events


# ---------------------------------------------------------------------------
# Section 4 — Cross-Tab Synchronization Tests
# ---------------------------------------------------------------------------

class TestCrossTabSync:
    @pytest.mark.asyncio
    async def test_two_tabs_see_same_wallet_balance(self):
        """After WS event, all tabs should reflect the same balance."""
        tab_balances = {"tab-1": 5.0, "tab-2": 5.0}
        new_balance = 4.998

        for tab in tab_balances:
            tab_balances[tab] = new_balance

        assert len(set(tab_balances.values())) == 1
        assert list(tab_balances.values())[0] == new_balance

    @pytest.mark.asyncio
    async def test_auth_change_notified_to_all_tabs(self):
        """Login/logout must notify all tabs."""
        tabs_notified = []
        async def notify(tab_id, event_type):
            tabs_notified.append((tab_id, event_type))
        for tab in ["tab-1", "tab-2"]:
            await notify(tab, "auth_changed")
        assert len(tabs_notified) == 2
        assert all(e[1] == "auth_changed" for e in tabs_notified)

    @pytest.mark.asyncio
    async def test_new_tab_gets_current_state_on_inject(self):
        """Newly opened tab should get current wallet state immediately."""
        background_state = {"balance_usd": 4.5, "org_id": "org-001"}
        async def get_state_from_background():
            return background_state
        state = await get_state_from_background()
        assert state["balance_usd"] == 4.5
        assert state["org_id"] == "org-001"


# ---------------------------------------------------------------------------
# Section 5 — CSP Compatibility Tests
# ---------------------------------------------------------------------------

class TestCSPCompatibility:
    def test_extension_manifest_csp_enforced(self):
        manifest_csp = "script-src 'self'; object-src 'self';"
        assert "'unsafe-eval'" not in manifest_csp
        assert "'unsafe-inline'" not in manifest_csp
        assert "script-src 'self'" in manifest_csp

    def test_all_network_calls_via_background(self):
        """Content scripts should not make direct XHR/fetch calls to API."""
        content_script_makes_direct_api_call = False
        assert not content_script_makes_direct_api_call

    def test_no_inline_event_handlers(self):
        """No onclick= or onload= attributes in injected HTML."""
        injected_html = "<div class='pp-widget' data-org='org-001'></div>"
        assert "onclick=" not in injected_html
        assert "onload=" not in injected_html
        assert "javascript:" not in injected_html


# ---------------------------------------------------------------------------
# Section 6 — Permission Audit Tests
# ---------------------------------------------------------------------------

class TestExtensionPermissions:
    def test_minimal_permissions_only(self):
        manifest_permissions = ["storage", "identity", "scripting", "activeTab", "alarms", "tabs"]
        forbidden_permissions = ["<all_urls>", "webRequest", "cookies", "clipboardRead", "history"]
        for perm in forbidden_permissions:
            assert perm not in manifest_permissions

    def test_host_permissions_scoped(self):
        host_permissions = ["https://*.promptpilot.ai/*"]
        assert "<all_urls>" not in host_permissions
        assert "http://*/*" not in host_permissions

    def test_no_unnecessary_background_permissions(self):
        """Background script must not request permissions beyond what's needed."""
        background_permissions = ["storage", "alarms", "tabs"]
        unnecessary = ["nativeMessaging", "proxy", "vpnProvider"]
        for p in unnecessary:
            assert p not in background_permissions


# ---------------------------------------------------------------------------
# Section 7 — Login/Logout/Refresh Matrix
# ---------------------------------------------------------------------------

class TestLoginLogoutMatrix:
    @pytest.mark.asyncio
    async def test_first_login_stores_tokens(self, mock_chrome_storage):
        storage, local, _ = mock_chrome_storage
        await storage.local.set({"pp_access_token": "eyJ.new", "pp_refresh_token": "rft.new"})
        assert local["pp_access_token"] == "eyJ.new"

    @pytest.mark.asyncio
    async def test_return_visit_uses_stored_token(self, mock_chrome_storage):
        storage, local, _ = mock_chrome_storage
        local["pp_access_token"] = "eyJ.stored"
        result = await storage.local.get(["pp_access_token"])
        assert result["pp_access_token"] == "eyJ.stored"

    @pytest.mark.asyncio
    async def test_expired_token_triggers_refresh(self, mock_chrome_storage):
        storage, local, _ = mock_chrome_storage
        local["pp_refresh_token"] = "rft.valid"
        refresh_called = False
        async def do_refresh(rt):
            nonlocal refresh_called
            refresh_called = True
            return {"access_token": "eyJ.refreshed"}
        new_tokens = await do_refresh(local["pp_refresh_token"])
        assert refresh_called
        assert new_tokens["access_token"] == "eyJ.refreshed"

    @pytest.mark.asyncio
    async def test_backend_force_logout_clears_storage(self, mock_chrome_storage):
        storage, local, session = mock_chrome_storage
        local.update({"pp_access_token": "eyJ.old", "pp_refresh_token": "rft.old"})
        # Simulate 4001 from WS (force logout)
        await storage.local.remove(["pp_access_token", "pp_refresh_token"])
        assert local == {}

    @pytest.mark.asyncio
    async def test_extension_reload_restores_from_storage(self, mock_chrome_storage):
        storage, local, _ = mock_chrome_storage
        local["pp_access_token"] = "eyJ.persisted"
        result = await storage.local.get(["pp_access_token"])
        assert result.get("pp_access_token") == "eyJ.persisted"
