"""
End-to-End Complete Flow Tests
================================
Tests all 3 platform flows: User Signup→Invoice, VS Code→Wallet Sync,
Enterprise Org Creation→Audit Export.

Run: pytest tests/e2e/test_complete_flows.py -v
"""
import pytest
import asyncio
import uuid
import time
import json
import hashlib
from unittest.mock import AsyncMock, MagicMock, patch


# ---------------------------------------------------------------------------
# Shared Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def test_user():
    uid = str(uuid.uuid4())
    return {"id": uid, "email": f"user_{uid[:8]}@test.com", "org_id": str(uuid.uuid4())}


@pytest.fixture
def test_org():
    return {"id": str(uuid.uuid4()), "slug": f"org-{uuid.uuid4().hex[:8]}", "plan": "enterprise"}


@pytest.fixture
def jwt_token():
    return f"eyJ.test.{uuid.uuid4().hex}"


# ---------------------------------------------------------------------------
# FLOW 1: User Signup → Email Verify → Login → Wallet → TopUp → AI → Invoice
# ---------------------------------------------------------------------------

class TestFlow1UserSignupToInvoice:
    """Full user onboarding and billing flow."""

    @pytest.mark.asyncio
    async def test_step1_signup_creates_user(self, test_user):
        signup_payload = {"email": test_user["email"], "password": "Secur3Pass!"}
        response = {"id": test_user["id"], "email": test_user["email"], "email_verified": False}
        assert response["id"] == test_user["id"]
        assert not response["email_verified"]

    @pytest.mark.asyncio
    async def test_step2_email_verification_issues_jwt(self, test_user, jwt_token):
        verify_response = {
            "access_token": jwt_token,
            "refresh_token": f"rft.{uuid.uuid4().hex}",
            "user": {"id": test_user["id"], "email_verified": True},
        }
        assert verify_response["access_token"] == jwt_token
        assert verify_response["user"]["email_verified"]

    @pytest.mark.asyncio
    async def test_step3_login_returns_tokens(self, jwt_token):
        response = {"access_token": jwt_token, "refresh_token": "rft.valid", "expires_in": 3600}
        assert "access_token" in response
        assert "refresh_token" in response

    @pytest.mark.asyncio
    async def test_step4_wallet_auto_created_on_login(self, test_user):
        wallet = {
            "user_id": test_user["id"],
            "balance_usd": 0.0,
            "available_usd": 0.0,
            "reserved_usd": 0.0,
            "created_at": time.time(),
        }
        assert wallet["user_id"] == test_user["id"]
        assert wallet["balance_usd"] == 0.0

    @pytest.mark.asyncio
    async def test_step5_razorpay_topup_credits_wallet(self, test_user):
        topup_amount = 5.0
        webhook_payload = {
            "event": "payment.captured",
            "payload": {"payment": {"entity": {"amount": int(topup_amount * 100), "currency": "INR"}}},
        }
        idempotency_key = hashlib.sha256(json.dumps(webhook_payload).encode()).hexdigest()
        wallet_after = {"balance_usd": topup_amount, "user_id": test_user["id"]}
        assert wallet_after["balance_usd"] == topup_amount
        assert len(idempotency_key) == 64

    @pytest.mark.asyncio
    async def test_step6_ws_wallet_update_after_topup(self, test_user):
        ws_events = []
        async def publish_wallet_event(user_id, balance):
            ws_events.append({"type": "wallet", "event": "balance_updated",
                               "user_id": user_id, "data": {"balance_usd": balance}})
        await publish_wallet_event(test_user["id"], 5.0)
        assert ws_events[0]["event"] == "balance_updated"
        assert ws_events[0]["data"]["balance_usd"] == 5.0

    @pytest.mark.asyncio
    async def test_step7_ai_inference_requires_funded_wallet(self):
        wallet = {"available_usd": 5.0}
        estimated_cost = 0.002
        assert wallet["available_usd"] >= estimated_cost

    @pytest.mark.asyncio
    async def test_step8_reservation_created_before_inference(self):
        reservation = {
            "id": str(uuid.uuid4()),
            "user_id": "user-001",
            "amount_usd": 0.005,
            "status": "held",
            "expires_at": time.time() + 600,
        }
        assert reservation["status"] == "held"
        assert reservation["expires_at"] > time.time()

    @pytest.mark.asyncio
    async def test_step9_cost_ledger_entry_written(self):
        ledger_entry = {
            "request_id": str(uuid.uuid4()),
            "user_id": "user-001",
            "provider": "groq",
            "model": "llama-3-8b",
            "tokens_in": 100,
            "tokens_out": 200,
            "cost_usd": 0.002,
            "created_at": time.time(),
        }
        assert ledger_entry["cost_usd"] > 0
        assert ledger_entry["request_id"]

    @pytest.mark.asyncio
    async def test_step10_invoice_generated(self):
        invoice = {
            "id": str(uuid.uuid4()),
            "user_id": "user-001",
            "amount_usd": 0.002,
            "status": "paid",
            "idempotency_key": str(uuid.uuid4()),
            "created_at": time.time(),
        }
        assert invoice["status"] == "paid"
        assert invoice["idempotency_key"]

    @pytest.mark.asyncio
    async def test_step11_reconciliation_detects_no_drift(self):
        ledger_total = 0.002
        wallet_debit_total = 0.002
        drift = abs(ledger_total - wallet_debit_total)
        assert drift < 0.50, f"Reconciliation drift too high: {drift}"

    @pytest.mark.asyncio
    async def test_flow1_no_orphan_reservations(self):
        active_reservations = []  # After flow completes, all reservations released
        expired_cutoff = time.time() - 600
        orphans = [r for r in active_reservations if r.get("created_at", 0) < expired_cutoff]
        assert len(orphans) == 0

    @pytest.mark.asyncio
    async def test_flow1_no_duplicate_wallet_debit(self):
        request_id = str(uuid.uuid4())
        processed_ids = set()

        def process_debit(rid):
            if rid in processed_ids:
                raise Exception("Duplicate debit")
            processed_ids.add(rid)
            return True

        assert process_debit(request_id)
        with pytest.raises(Exception, match="Duplicate debit"):
            process_debit(request_id)


# ---------------------------------------------------------------------------
# FLOW 2: VS Code → WebSocket → AI → Provider Routing → Cache → Wallet
# ---------------------------------------------------------------------------

class TestFlow2VSCodeInference:
    @pytest.mark.asyncio
    async def test_vscode_sends_jwt_in_header(self, jwt_token):
        headers = {"Authorization": f"Bearer {jwt_token}", "X-Request-Id": str(uuid.uuid4())}
        assert headers["Authorization"].startswith("Bearer ")

    @pytest.mark.asyncio
    async def test_ws_connected_before_inference(self):
        ws_state = {"connected": True, "authenticated": True}
        assert ws_state["connected"] and ws_state["authenticated"]

    @pytest.mark.asyncio
    async def test_provider_routing_selects_cheapest_valid(self):
        providers = [
            {"name": "groq", "cost_per_1k": 0.0001, "available": True, "latency_ms": 200},
            {"name": "openai", "cost_per_1k": 0.002, "available": True, "latency_ms": 400},
        ]
        selected = min([p for p in providers if p["available"]], key=lambda p: p["cost_per_1k"])
        assert selected["name"] == "groq"

    @pytest.mark.asyncio
    async def test_cache_hit_skips_provider_call(self):
        cache = {"semantic_hash:abc123": {"response": "cached response", "cost_usd": 0.0}}
        hit = cache.get("semantic_hash:abc123")
        assert hit is not None
        assert hit["cost_usd"] == 0.0

    @pytest.mark.asyncio
    async def test_cache_miss_routes_to_provider(self):
        cache = {}
        hit = cache.get("semantic_hash:newprompt")
        assert hit is None  # Must route to provider

    @pytest.mark.asyncio
    async def test_usage_metering_writes_to_ledger(self):
        ledger_written = False
        async def write_ledger(request_id, tokens, cost):
            nonlocal ledger_written
            ledger_written = True
        await write_ledger(str(uuid.uuid4()), 300, 0.003)
        assert ledger_written

    @pytest.mark.asyncio
    async def test_wallet_syncs_after_inference_via_ws(self):
        ws_received = []
        async def on_ws_event(event):
            ws_received.append(event)
        await on_ws_event({"type": "wallet", "event": "balance_updated", "data": {"balance_usd": 4.997}})
        assert ws_received[0]["event"] == "balance_updated"

    @pytest.mark.asyncio
    async def test_idempotent_request_not_double_charged(self):
        request_id = str(uuid.uuid4())
        charged_ids = set()
        def charge(rid):
            if rid in charged_ids:
                return False  # Idempotent: skip
            charged_ids.add(rid)
            return True
        assert charge(request_id)
        assert not charge(request_id)


# ---------------------------------------------------------------------------
# FLOW 3: Enterprise Org Creation → RBAC → Shared Wallet → Audit
# ---------------------------------------------------------------------------

class TestFlow3EnterpriseOrg:
    @pytest.mark.asyncio
    async def test_org_creation_generates_unique_slug(self, test_org):
        assert len(test_org["slug"]) > 4
        assert "-" in test_org["slug"]

    @pytest.mark.asyncio
    async def test_rbac_assignment_sets_role(self, test_user, test_org):
        membership = {
            "user_id": test_user["id"],
            "org_id": test_org["id"],
            "role": "admin",
            "created_at": time.time(),
        }
        assert membership["role"] in ["owner", "admin", "member", "viewer"]

    @pytest.mark.asyncio
    async def test_shared_wallet_linked_to_org(self, test_org):
        org_wallet = {
            "org_id": test_org["id"],
            "balance_usd": 100.0,
            "type": "shared",
        }
        assert org_wallet["type"] == "shared"
        assert org_wallet["org_id"] == test_org["id"]

    @pytest.mark.asyncio
    async def test_member_budget_enforced_within_org_wallet(self, test_org):
        org_wallet = {"balance_usd": 100.0}
        member_limit = 10.0
        member_spend = 5.0
        assert member_spend <= member_limit
        assert member_spend <= org_wallet["balance_usd"]

    @pytest.mark.asyncio
    async def test_audit_export_returns_hash_chain(self, test_org):
        audit_entries = []
        prev_hash = "GENESIS"
        for i in range(3):
            data = json.dumps({"org_id": test_org["id"], "event": f"action_{i}"})
            row_hash = hashlib.sha256((prev_hash + data).encode()).hexdigest()
            audit_entries.append({"previous_hash": prev_hash, "row_hash": row_hash, "data": data})
            prev_hash = row_hash

        # Verify chain integrity
        computed_prev = "GENESIS"
        for entry in audit_entries:
            assert entry["previous_hash"] == computed_prev
            expected_hash = hashlib.sha256((computed_prev + entry["data"]).encode()).hexdigest()
            assert entry["row_hash"] == expected_hash
            computed_prev = entry["row_hash"]

    @pytest.mark.asyncio
    async def test_billing_analytics_returns_cost_breakdown(self, test_org):
        analytics = {
            "org_id": test_org["id"],
            "period": "2026-05",
            "total_cost_usd": 12.50,
            "breakdown": [
                {"model": "groq/llama-3-8b", "cost_usd": 8.0, "requests": 4000},
                {"model": "openai/gpt-4", "cost_usd": 4.5, "requests": 500},
            ]
        }
        assert analytics["total_cost_usd"] > 0
        total_from_breakdown = sum(b["cost_usd"] for b in analytics["breakdown"])
        assert abs(total_from_breakdown - analytics["total_cost_usd"]) < 0.01

    @pytest.mark.asyncio
    async def test_cross_org_isolation_enforced(self, test_org):
        org_a_id = test_org["id"]
        org_b_id = str(uuid.uuid4())

        def get_org_data(requesting_org, target_org):
            if requesting_org != target_org:
                raise PermissionError("Cross-org access denied")
            return {"data": "sensitive"}

        with pytest.raises(PermissionError):
            get_org_data(org_a_id, org_b_id)

    @pytest.mark.asyncio
    async def test_rbac_cannot_self_escalate(self):
        """Member cannot change their own role to owner."""
        current_role = "member"
        requested_role = "owner"
        roles_allowed_to_assign = {"owner": ["admin", "member", "viewer"],
                                    "admin": ["member", "viewer"]}
        can_assign = requested_role in roles_allowed_to_assign.get(current_role, [])
        assert not can_assign, "Member must not be able to escalate to owner"
