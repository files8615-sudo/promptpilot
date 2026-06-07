import pytest
import pytest_asyncio
import hmac
import hashlib
import json
import os
from database.models import User, Subscription, Plan
from sqlalchemy import select

# We mock RAZORPAY_WEBHOOK_SECRET for the test via monkeypatch inside tests

@pytest_asyncio.fixture(scope="function")
async def setup_data(db_service):
    # 1. Create a User
    user = await db_service.create_user(
        username="webhookuser",
        email="webhook@example.com",
        password="password123"
    )
    
    # 2. Create a Plan
    plan = Plan(
        code="webhook-pro",
        name="Webhook Pro Pilot",
        monthly_prompt_limit=100000,
        price_inr=99900,
        active=True
    )
    db_service.db.add(plan)
    await db_service.db.commit()
    await db_service.db.refresh(plan)
    
    # 3. Create a Subscription for this user (not yet tied to Razorpay, or simulate it)
    sub = Subscription(
        user_id=user.id,
        plan_id=plan.id,
        active=False,
        payment_provider="razorpay",
        external_customer_id="sub_dummy_123"
    )
    db_service.db.add(sub)
    await db_service.db.commit()
    await db_service.db.refresh(sub)
    
    # 4. Bind webhook secret locally in environment just in case any background tasks depend on it at setup
    return {"user": user, "plan": plan, "subscription": sub}


def generate_razorpay_signature(payload_dict, secret):
    payload_body = json.dumps(payload_dict, separators=(',', ':'))
    signature = hmac.new(
        secret.encode('utf-8'),
        payload_body.encode('utf-8'),
        hashlib.sha256
    ).hexdigest()
    return signature, payload_body


@pytest.mark.asyncio
async def test_razorpay_subscription_charged_webhook(client, setup_data, db_service, monkeypatch):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "dummy_webhook_secret")
    user = setup_data["user"]
    plan = setup_data["plan"]
    
    payload = {
        "event": "subscription.charged",
        "payload": {
            "subscription": {
                "entity": {
                    "id": "sub_dummy_123",
                    "notes": {
                        "user_id": str(user.id),
                        "plan_code": plan.code
                    }
                }
            }
        }
    }
    
    sig, raw_body = generate_razorpay_signature(payload, "dummy_webhook_secret")
    
    import uuid
    response = client.post(
        "/api/billing/webhook/razorpay", 
        data=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": sig,
            "X-Razorpay-Event-Id": str(uuid.uuid4())
        }
    )
    
    assert response.status_code == 200
    assert response.json() == {"status": "received", "provider": "razorpay", "event_type": "subscription.charged"}
    
    # Verify the database updated
    user_id_val = user.id
    db_service.db.expire_all()
    result = await db_service.db.execute(select(Subscription).filter(Subscription.user_id == user_id_val).order_by(Subscription.id.desc()))
    sub = result.scalars().first()
    assert sub is not None
    assert sub.active is True
    assert sub.quota_used == 0


@pytest.mark.asyncio
async def test_razorpay_subscription_halted_webhook(client, setup_data, db_service, monkeypatch):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "dummy_webhook_secret")
    user = setup_data["user"]
    plan = setup_data["plan"]
    
    # First, make it active
    sub = setup_data["subscription"]
    sub.active = True
    await db_service.db.commit()
    
    payload = {
        "event": "subscription.halted",
        "payload": {
            "subscription": {
                "entity": {
                    "id": "sub_dummy_123",
                    "notes": {
                        "user_id": str(user.id),
                        "plan_code": plan.code
                    }
                }
            }
        }
    }
    
    sig, raw_body = generate_razorpay_signature(payload, "dummy_webhook_secret")
    
    import uuid
    response = client.post(
        "/api/billing/webhook/razorpay", 
        data=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": sig,
            "X-Razorpay-Event-Id": str(uuid.uuid4())
        }
    )
    
    assert response.status_code == 200
    
    # Verify the database updated
    # Expire all objects in the test session to force a fresh DB read
    user_id_val = user.id
    db_service.db.expire_all()
    result = await db_service.db.execute(select(Subscription).filter(Subscription.user_id == user_id_val).order_by(Subscription.id.desc()))
    updated_sub = result.scalars().first()
    assert updated_sub.active is False
