"""
E2E Billing Flow Tests — Full checkout to subscription activation
Tests Razorpay and Stripe payment flows end-to-end against real database.
"""
import asyncio
import hashlib
import hmac
import json
import os
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import (
    AsyncSessionLocal, Subscription, FinancialLedger, 
    ProcessedWebhook, User
)


@pytest.fixture
async def db():
    async with AsyncSessionLocal() as session:
        yield session


@pytest.fixture
async def test_user(db: AsyncSession):
    """Create a test user for billing flows"""
    user = User(
        username="test-billing-user",
        email="billing@test.com",
        api_key_hash=hashlib.sha256(b"test-key").hexdigest()
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


@pytest.mark.asyncio
async def test_razorpay_checkout_to_activation(test_user, db: AsyncSession):
    """Test full Razorpay flow: checkout → order → webhook → subscription"""
    from api import app
    
    async with AsyncClient(app=app, base_url="http://test") as client:
        response = await client.post(
            "/payments/checkout",
            json={
                "plan_code": "pro",
                "country_code": "IN",
                "customer_email": test_user.email,
                "success_url": "/billing/success",
                "cancel_url": "/billing/cancel"
            },
            headers={"Authorization": f"Bearer test-token-{test_user.id}"}
        )
        
        assert response.status_code == 200
        data = response.json()
        assert data["provider"] == "razorpay"
        assert data["plan_code"] == "pro"
        order_id = data["order_id"]
        
        razorpay_signature = hmac.new(
            os.getenv("RAZORPAY_KEY_SECRET", "test").encode(),
            f"{order_id}|test_payment_id".encode(),
            hashlib.sha256
        ).hexdigest()
        
        webhook_payload = {
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "test_payment_id",
                        "order_id": order_id,
                        "amount": 59900,
                        "currency": "INR",
                        "status": "captured"
                    }
                }
            }
        }
        
        webhook_response = await client.post(
            "/payments/webhook/razorpay",
            json=webhook_payload,
            headers={
                "X-Razorpay-Signature": razorpay_signature,
                "X-Razorpay-Event-Id": "test_event_123"
            }
        )
        
        assert webhook_response.status_code in (200, 202)
        
        await asyncio.sleep(2)
        
        subscription = await db.execute(
            select(Subscription).where(
                Subscription.user_id == test_user.id,
                Subscription.active == True
            )
        )
        sub = subscription.scalar_one_or_none()
        assert sub is not None
        assert sub.external_order_id == order_id
        
        ledger = await db.execute(
            select(FinancialLedger).where(
                FinancialLedger.provider_payment_id == "test_payment_id"
            )
        )
        ledger_entry = ledger.scalar_one_or_none()
        assert ledger_entry is not None
        assert ledger_entry.gross_amount == Decimal("599.00")


@pytest.mark.asyncio
async def test_webhook_replay_idempotent(test_user, db: AsyncSession):
    """Replaying the same webhook event_id should be idempotent"""
    from api import app
    
    event_id = "evt_replay_test_001"
    webhook_payload = {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_replay_test",
                    "order_id": "order_replay_test",
                    "amount": 9900,
                    "currency": "INR",
                    "status": "captured"
                }
            }
        }
    }
    
    signature = hmac.new(
        os.getenv("RAZORPAY_KEY_SECRET", "test").encode(),
        json.dumps(webhook_payload).encode(),
        hashlib.sha256
    ).hexdigest()
    
    async with AsyncClient(app=app, base_url="http://test") as client:
        resp1 = await client.post(
            "/payments/webhook/razorpay",
            json=webhook_payload,
            headers={
                "X-Razorpay-Signature": signature,
                "X-Razorpay-Event-Id": event_id
            }
        )
        assert resp1.status_code in (200, 202)
        
        resp2 = await client.post(
            "/payments/webhook/razorpay",
            json=webhook_payload,
            headers={
                "X-Razorpay-Signature": signature,
                "X-Razorpay-Event-Id": event_id
            }
        )
        assert resp2.status_code == 202
        
        webhooks = await db.execute(
            select(ProcessedWebhook).where(
                ProcessedWebhook.event_id == event_id
            )
        )
        webhook_list = list(webhooks.scalars())
        assert len(webhook_list) == 1


@pytest.mark.asyncio
async def test_stripe_webhook_idempotency():
    """Stripe webhook with same idempotency key should not duplicate ledger entries"""
    from api import app
    
    idempotency_key = "idempotency_test_001"
    webhook_payload = {
        "type": "checkout.session.completed",
        "id": "evt_stripe_test",
        "data": {
            "object": {
                "id": "cs_test_123",
                "payment_status": "paid",
                "amount_total": 59900,
                "currency": "usd",
                "customer_email": "stripe@test.com",
                "metadata": {
                    "plan_code": "pro",
                    "user_id": "test_user_stripe"
                }
            }
        }
    }
    
    import stripe
    stripe_signature = stripe.WebhookSignature.generate_header(
        json.dumps(webhook_payload),
        os.getenv("STRIPE_WEBHOOK_SECRET", "whsec_test"),
        timestamp=int(asyncio.get_event_loop().time())
    )
    
    async with AsyncClient(app=app, base_url="http://test") as client:
        async with AsyncSessionLocal() as db:
            # First webhook
            resp1 = await client.post(
                "/payments/webhook/stripe",
                json=webhook_payload,
                headers={
                    "Stripe-Signature": stripe_signature,
                    "Idempotency-Key": idempotency_key
                }
            )
            assert resp1.status_code in (200, 202)
            
            # Replay with same idempotency key
            resp2 = await client.post(
                "/payments/webhook/stripe",
                json=webhook_payload,
                headers={
                    "Stripe-Signature": stripe_signature,
                    "Idempotency-Key": idempotency_key
                }
            )
            assert resp2.status_code == 202  # Already processed
            
            # Verify only one ledger entry created
            ledger_entries = await db.execute(
                select(FinancialLedger).where(
                    FinancialLedger.provider_payment_id == "cs_test_123"
                )
            )
            entries = list(ledger_entries.scalars())
            assert len(entries) == 1, f"Expected 1 ledger entry, got {len(entries)}"


@pytest.mark.asyncio
async def test_webhook_replay_attack_different_payload():
    """Replaying event_id with different payload should be rejected"""
    from api import app
    
    event_id = "evt_security_test_001"
    
    payload_v1 = {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_original",
                    "amount": 9900,
                    "currency": "INR"
                }
            }
        }
    }
    
    payload_v2 = {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_modified",
                    "amount": 100,  # Attacker tries to reduce amount
                    "currency": "INR"
                }
            }
        }
    }
    
    sig1 = hmac.new(
        os.getenv("RAZORPAY_KEY_SECRET", "test").encode(),
        json.dumps(payload_v1).encode(),
        hashlib.sha256
    ).hexdigest()
    
    sig2 = hmac.new(
        os.getenv("RAZORPAY_KEY_SECRET", "test").encode(),
        json.dumps(payload_v2).encode(),
        hashlib.sha256
    ).hexdigest()
    
    async with AsyncClient(app=app, base_url="http://test") as client:
        resp1 = await client.post(
            "/payments/webhook/razorpay",
            json=payload_v1,
            headers={
                "X-Razorpay-Signature": sig1,
                "X-Razorpay-Event-Id": event_id
            }
        )
        assert resp1.status_code in (200, 202)
        
        # Replay with modified payload should be rejected
        resp2 = await client.post(
            "/payments/webhook/razorpay",
            json=payload_v2,
            headers={
                "X-Razorpay-Signature": sig2,
                "X-Razorpay-Event-Id": event_id
            }
        )
        # Should either reject as duplicate event_id or fail signature
        assert resp2.status_code in (202, 400, 403)
