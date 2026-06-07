import pytest
import pytest_asyncio
import asyncio
import hmac
import hashlib
import json
import uuid
import os
from httpx import AsyncClient, ASGITransport
from api import app
from database.models import User, Subscription, Plan, BillingLedger
from sqlalchemy import select

# We mock RAZORPAY_WEBHOOK_SECRET for the test via monkeypatch inside test functions

@pytest_asyncio.fixture(scope="function")
async def async_client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac

@pytest_asyncio.fixture(scope="function")
async def setup_data(db_service):
    user = await db_service.create_user(
        username="stormuser",
        email="storm@example.com",
        password="password123"
    )
    plan = Plan(
        code="storm-pro",
        name="Storm Pro",
        monthly_prompt_limit=1000,
        price_inr=50000,
        active=True
    )
    db_service.db.add(plan)
    await db_service.db.commit()
    await db_service.db.refresh(plan)
    
    sub = Subscription(
        user_id=user.id,
        plan_id=plan.id,
        active=False,
        payment_provider="razorpay",
        external_customer_id="sub_storm_123"
    )
    db_service.db.add(sub)
    await db_service.db.commit()
    return {"user": user, "plan": plan, "subscription": sub}

def generate_sig(payload_dict, secret):
    payload_body = json.dumps(payload_dict, separators=(',', ':'))
    signature = hmac.new(
        secret.encode('utf-8'),
        payload_body.encode('utf-8'),
        hashlib.sha256
    ).hexdigest()
    return signature, payload_body

@pytest.mark.asyncio
async def test_concurrent_webhook_storm(async_client, setup_data, db_service, monkeypatch):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "concurrency_secret")
    user = setup_data["user"]
    plan = setup_data["plan"]
    event_id = f"evt_{uuid.uuid4().hex}"
    
    payload = {
        "event": "subscription.charged",
        "payload": {
            "subscription": {
                "entity": {
                    "id": "sub_storm_123",
                    "notes": {
                        "user_id": str(user.id),
                        "plan_code": plan.code
                    }
                }
            },
            "payment": {
                "entity": {
                    "amount": 50000
                }
            }
        }
    }
    
    sig, raw_body = generate_sig(payload, "concurrency_secret")
    
    # Send 100 requests in parallel
    headers = {
        "Content-Type": "application/json",
        "X-Razorpay-Signature": sig,
        "X-Razorpay-Event-Id": event_id
    }
    
    tasks = [
        async_client.post("/api/billing/webhook/razorpay", content=raw_body, headers=headers)
        for _ in range(100)
    ]
    
    responses = await asyncio.gather(*tasks)
    
    # Assertions
    success_count = len([r for r in responses if r.status_code == 200])
    conflict_count = len([r for r in responses if r.status_code == 409])
    
    for r in responses:
        if r.status_code not in [200, 409]:
            print(f"Error Response ({r.status_code}): {r.text}")
            break # Just one is enough
    
    print(f"Success: {success_count}, Conflict: {conflict_count}")
    
    # Verify DB state: Only ONE processed webhook entry should exist for this event
    user_id = user.id
    db_service.db.expire_all()
    from database.models import ProcessedWebhook
    webhook_result = await db_service.db.execute(
        select(ProcessedWebhook).filter(ProcessedWebhook.event_id == event_id)
    )
    webhooks = webhook_result.scalars().all()
    
    # Verify subscription state
    sub_result = await db_service.db.execute(
        select(Subscription).filter(Subscription.user_id == user_id)
    )
    sub = sub_result.scalars().first()
    
    print(f"Webhook count: {len(webhooks)}")
    print(f"Subscription active: {sub.active}")
    
    assert len(webhooks) == 1, f"Expected 1 webhook entry, found {len(webhooks)}"
    assert sub.active is True
