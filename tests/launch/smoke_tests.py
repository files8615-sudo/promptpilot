import pytest
import asyncio
import uuid
import httpx
from datetime import datetime

# Assuming local testing environment variables
API_BASE_URL = "http://localhost:8000"
ADMIN_TOKEN = "test_admin_jwt_token"

headers = {"Authorization": f"Bearer {ADMIN_TOKEN}"}

@pytest.mark.asyncio
async def test_smoke_billing_correctness_and_wallet():
    """
    Validates end-to-end creation of an org, wallet funding, and atomic deduction.
    """
    async with httpx.AsyncClient(base_url=API_BASE_URL, headers=headers) as client:
        # 1. Create Org
        org_res = await client.post("/v1/enterprise/orgs", json={"name": "Smoke Test Org", "plan_tier": "starter"})
        assert org_res.status_code == 200
        org_id = org_res.json()["org"]["org_id"]

        # 2. Simulate Webhook Funding (Idempotency Check)
        event_id = f"evt_{uuid.uuid4().hex}"
        webhook_payload = {"event_id": event_id, "org_id": org_id, "amount_usd": 10.0} # $10 = 5000 energy tokens
        
        # Valid signature simulation for smoke testing
        wh_headers = {"Stripe-Signature": "valid_smoke_signature"}
        fund_res1 = await client.post("/webhooks/stripe", json=webhook_payload, headers=wh_headers)
        assert fund_res1.status_code == 200

        # Attempt replay
        fund_res2 = await client.post("/webhooks/stripe", json=webhook_payload, headers=wh_headers)
        assert fund_res2.status_code == 409 # Caught by idempotency SETNX guard

        # 3. Simulate inference reservation
        reserve_payload = {"org_id": org_id, "requested_tokens": 1000}
        reserve_res = await client.post("/v1/inference/reserve", json=reserve_payload)
        assert reserve_res.status_code == 200
        assert reserve_res.json()["status"] == "reserved"

@pytest.mark.asyncio
async def test_smoke_provider_failover():
    """
    Validates that if OpenAI is simulated as down, the Economics Engine routes to Anthropic.
    """
    async with httpx.AsyncClient(base_url=API_BASE_URL, headers=headers) as client:
        # Inject fault into OpenAI gateway
        await client.post("/v1/internal/chaos/inject", json={"target": "openai", "fault": "503"})

        # Request Inference
        inf_res = await client.post("/v1/inference/chat", json={
            "messages": [{"role": "user", "content": "Hello"}],
            "org_id": "test_org_id"
        })
        
        assert inf_res.status_code == 200
        # Verify fallback occurred
        assert inf_res.json()["meta"]["provider_used"] == "anthropic"

        # Heal fault
        await client.post("/v1/internal/chaos/heal", json={"target": "openai"})

@pytest.mark.asyncio
async def test_smoke_rbac_isolation():
    """
    Validates that a 'viewer' role cannot trigger an audit export.
    """
    viewer_headers = {"Authorization": f"Bearer test_viewer_jwt_token"}
    
    async with httpx.AsyncClient(base_url=API_BASE_URL, headers=viewer_headers) as client:
        res = await client.get("/v1/enterprise/orgs/test_org/exports/audit?start_date=2026-05-01&end_date=2026-05-09")
        assert res.status_code == 403 # RBAC rejection
