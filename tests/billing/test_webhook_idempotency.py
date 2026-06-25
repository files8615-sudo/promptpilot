"""
tests/billing/test_webhook_idempotency.py
=========================================
Webhook replay and idempotency tests using real PostgreSQL + Redis.

Markers: integration
Requires: docker-compose.integration.yml running.

Test coverage:
  1.  Razorpay first delivery accepted (HMAC valid, Redis NX succeeds)
  2.  Razorpay replay via Redis NX (Redis already holds the key)
  3.  Razorpay replay via DB fallback (Redis flushed, DB row exists)
  4.  Stripe timestamp tolerance (>5 min old → rejected)
  5.  Stripe valid delivery + replay
  6.  Concurrent replay storm — 20 coroutines same webhook_id → exactly 1 accepted
  7.  record_webhook_delivery delivery_count increments on replays
  8.  Idempotency key prevents duplicate energy ledger credits
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import time
import uuid
import os
import sys

import pytest
import pytest_asyncio

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

pytestmark = pytest.mark.integration

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from services.webhook_verifier import (
    WebhookVerifier,
    verify_razorpay_signature,
    verify_stripe_signature,
    record_webhook_delivery,
    is_webhook_replay,
    _local_replay_cache,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

RAZORPAY_SECRET = "integration_test_secret_razorpay"
STRIPE_SECRET   = "integration_test_secret_stripe"


def _razorpay_sig(payload: str, secret: str = RAZORPAY_SECRET) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def _stripe_sig(raw_body: bytes, secret: str = STRIPE_SECRET, ts: int | None = None) -> str:
    ts = ts or int(time.time())
    signed = f"{ts}.".encode() + raw_body
    sig = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


def _clear_local_cache(webhook_id: str, provider: str) -> None:
    """Purge in-process replay cache for a specific key (test isolation)."""
    key = f"webhook:processed:{provider}:{webhook_id}"
    with _local_replay_cache.lock:
        _local_replay_cache.cache.pop(key, None)
        try:
            _local_replay_cache.order.remove(key)
        except ValueError:
            pass


# ===========================================================================
# 1. Razorpay first delivery accepted
# ===========================================================================

class TestRazorpayWebhookFirstDelivery:

    @pytest.mark.asyncio
    async def test_first_delivery_accepted(self, billing_session: AsyncSession, redis_clean):
        webhook_id = f"pay_{uuid.uuid4().hex[:16]}"
        payload = f'{{"payment_id": "{webhook_id}", "amount": 5000}}'
        sig = _razorpay_sig(payload)

        _clear_local_cache(webhook_id, "razorpay")

        verifier = WebhookVerifier(razorpay_secret=RAZORPAY_SECRET)
        is_valid, reason = await verifier.verify_razorpay_webhook(
            billing_session, payload, sig, webhook_id, "payment.captured"
        )

        assert is_valid is True, f"First delivery must be accepted; reason: {reason}"
        assert reason == "OK"

    @pytest.mark.asyncio
    async def test_invalid_hmac_rejected(self, billing_session: AsyncSession, redis_clean):
        webhook_id = f"pay_{uuid.uuid4().hex[:16]}"
        payload = f'{{"payment_id": "{webhook_id}", "amount": 5000}}'
        bad_sig = "deadbeef" * 8  # invalid sig

        verifier = WebhookVerifier(razorpay_secret=RAZORPAY_SECRET)
        is_valid, reason = await verifier.verify_razorpay_webhook(
            billing_session, payload, bad_sig, webhook_id, "payment.captured"
        )

        assert is_valid is False
        assert "signature" in reason.lower()


# ===========================================================================
# 2. Razorpay replay via Redis NX
# ===========================================================================

class TestRazorpayReplayRedis:

    @pytest.mark.asyncio
    async def test_redis_replay_rejected(self, billing_session: AsyncSession, redis_clean):
        """Redis holds the key from first delivery → second delivery rejected."""
        webhook_id = f"pay_{uuid.uuid4().hex[:16]}"
        payload = f'{{"payment_id": "{webhook_id}", "amount": 5000}}'
        sig = _razorpay_sig(payload)

        verifier = WebhookVerifier(razorpay_secret=RAZORPAY_SECRET)

        # First delivery — seeds Redis
        _clear_local_cache(webhook_id, "razorpay")
        ok, _ = await verifier.verify_razorpay_webhook(
            billing_session, payload, sig, webhook_id, "payment.captured"
        )
        assert ok is True

        # Second delivery — same process (local cache will also catch it)
        second_ok, second_reason = await verifier.verify_razorpay_webhook(
            billing_session, payload, sig, webhook_id, "payment.captured"
        )
        assert second_ok is False
        assert "replay" in second_reason.lower()


# ===========================================================================
# 3. Razorpay replay via DB fallback
# ===========================================================================

class TestRazorpayReplayDbFallback:

    @pytest.mark.asyncio
    async def test_db_fallback_catches_replay_after_cache_cleared(
        self, billing_session: AsyncSession, redis_clean
    ):
        """
        After first delivery: flush Redis + clear local cache.
        Second delivery must still be rejected via DB layer.
        """
        webhook_id = f"pay_{uuid.uuid4().hex[:16]}"
        payload = f'{{"payment_id": "{webhook_id}", "amount": 5000}}'
        sig = _razorpay_sig(payload)

        verifier = WebhookVerifier(razorpay_secret=RAZORPAY_SECRET)

        # First delivery — writes to DB
        _clear_local_cache(webhook_id, "razorpay")
        ok, _ = await verifier.verify_razorpay_webhook(
            billing_session, payload, sig, webhook_id, "payment.captured"
        )
        assert ok is True

        # Clear both Redis and local memory cache to simulate restart
        await redis_clean.flushdb()
        _clear_local_cache(webhook_id, "razorpay")

        # Second delivery — Redis & local cache miss, but DB should block it
        second_ok, second_reason = await verifier.verify_razorpay_webhook(
            billing_session, payload, sig, webhook_id, "payment.captured"
        )
        assert second_ok is False, (
            "DB fallback must catch replay even after Redis + local cache cleared"
        )
        assert "replay" in second_reason.lower()


# ===========================================================================
# 4. Stripe timestamp tolerance
# ===========================================================================

class TestStripeTimestampTolerance:

    @pytest.mark.asyncio
    async def test_stale_timestamp_rejected(self, billing_session: AsyncSession, redis_clean):
        """Stripe signature older than 5 minutes must be rejected."""
        raw_body = b'{"id": "evt_stale", "type": "payment_intent.succeeded"}'
        stale_ts = int(time.time()) - 400  # 400 seconds ago (> 5-min tolerance)
        sig = _stripe_sig(raw_body, ts=stale_ts)

        verifier = WebhookVerifier(stripe_secret=STRIPE_SECRET)
        is_valid, reason = await verifier.verify_stripe_webhook(
            billing_session, raw_body, sig,
            webhook_id="evt_stale", event_type="payment_intent.succeeded",
        )
        assert is_valid is False
        assert "signature" in reason.lower()

    @pytest.mark.asyncio
    async def test_fresh_timestamp_accepted(self, billing_session: AsyncSession, redis_clean):
        webhook_id = f"evt_{uuid.uuid4().hex[:16]}"
        raw_body = f'{{"id": "{webhook_id}", "type": "payment_intent.succeeded"}}'.encode()
        sig = _stripe_sig(raw_body)  # current timestamp

        _clear_local_cache(webhook_id, "stripe")

        verifier = WebhookVerifier(stripe_secret=STRIPE_SECRET)
        is_valid, reason = await verifier.verify_stripe_webhook(
            billing_session, raw_body, sig,
            webhook_id=webhook_id, event_type="payment_intent.succeeded",
        )
        assert is_valid is True, f"Fresh Stripe webhook must be accepted; reason: {reason}"


# ===========================================================================
# 5. Stripe valid + replay
# ===========================================================================

class TestStripeReplay:

    @pytest.mark.asyncio
    async def test_stripe_replay_rejected(self, billing_session: AsyncSession, redis_clean):
        webhook_id = f"evt_{uuid.uuid4().hex[:16]}"
        raw_body = f'{{"id": "{webhook_id}"}}'.encode()
        sig = _stripe_sig(raw_body)

        verifier = WebhookVerifier(stripe_secret=STRIPE_SECRET)

        _clear_local_cache(webhook_id, "stripe")
        ok, _ = await verifier.verify_stripe_webhook(
            billing_session, raw_body, sig, webhook_id, "charge.succeeded"
        )
        assert ok is True

        # Replay
        replay_ok, replay_reason = await verifier.verify_stripe_webhook(
            billing_session, raw_body, sig, webhook_id, "charge.succeeded"
        )
        assert replay_ok is False
        assert "replay" in replay_reason.lower()


# ===========================================================================
# 6. Concurrent replay storm
# ===========================================================================

class TestConcurrentReplayStorm:

    @pytest.mark.asyncio
    async def test_exactly_one_accepted_under_concurrent_replay(
        self, pg_session_factory, redis_clean
    ):
        """
        20 coroutines fire the same webhook_id simultaneously.
        Only 1 must be accepted; 19 must be rejected.
        Redis SET NX guarantees exactly-once even under concurrency.
        """
        webhook_id = f"storm_{uuid.uuid4().hex[:16]}"
        payload = f'{{"payment_id": "{webhook_id}", "amount": 9900}}'
        sig = _razorpay_sig(payload)

        verifier = WebhookVerifier(razorpay_secret=RAZORPAY_SECRET)

        _clear_local_cache(webhook_id, "razorpay")

        async def _attempt(factory) -> bool:
            async with factory() as session:
                ok, _ = await verifier.verify_razorpay_webhook(
                    session, payload, sig, webhook_id, "payment.captured"
                )
                return ok

        results = await asyncio.gather(
            *[_attempt(pg_session_factory) for _ in range(20)],
            return_exceptions=True,
        )

        accepted = sum(1 for r in results if r is True)
        rejected = sum(1 for r in results if r is False)

        assert accepted == 1, f"Expected exactly 1 accepted under storm, got {accepted}"
        assert rejected == 19, f"Expected 19 rejected, got {rejected}"


# ===========================================================================
# 7. delivery_count increments on replays
# ===========================================================================

class TestWebhookDeliveryCount:

    @pytest.mark.asyncio
    async def test_delivery_count_increments_on_replays(self, billing_session: AsyncSession):
        """record_webhook_delivery increments delivery_count for each replay."""
        webhook_id = f"dcount_{uuid.uuid4().hex[:12]}"
        payload_hash = hashlib.sha256(b"test").hexdigest()

        # First delivery
        is_new = await record_webhook_delivery(
            billing_session, "razorpay", webhook_id, "payment.captured",
            payload_hash, True, 200,
        )
        assert is_new is True

        # 3 replays
        for _ in range(3):
            is_new = await record_webhook_delivery(
                billing_session, "razorpay", webhook_id, "payment.captured",
                payload_hash, True, 200,
            )
            assert is_new is False

        # Verify delivery_count = 4 (1 original + 3 replays)
        row = await billing_session.execute(
            text(
                "SELECT delivery_count FROM webhook_delivery_log "
                "WHERE provider='razorpay' AND webhook_id=:wid"
            ),
            {"wid": webhook_id},
        )
        count = row.scalar_one()
        assert count == 4, f"Expected delivery_count=4, got {count}"


# ===========================================================================
# 8. Idempotency key prevents duplicate energy_ledger credits
# ===========================================================================

class TestLedgerIdempotency:

    @pytest.mark.asyncio
    async def test_idempotency_key_prevents_duplicate_credit(self, billing_session: AsyncSession):
        """
        Inserting two energy_ledger rows with the same idempotency_key raises
        IntegrityError — preventing double-credit on webhook replay.
        """
        from sqlalchemy.exc import IntegrityError

        user_id = f"idem_user_{uuid.uuid4().hex[:8]}"
        idem_key = f"pay_{uuid.uuid4().hex}"
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        insert_sql = text(
            """
            INSERT INTO energy_ledger (user_id, delta_points, reason, idempotency_key, created_at)
            VALUES (:uid, 500, 'payment_credit', :key, :now)
            """
        )

        from datetime import datetime, timezone
        await billing_session.execute(insert_sql, {
            "uid": user_id, "key": idem_key, "now": now,
        })
        await billing_session.commit()

        with pytest.raises(IntegrityError, match="idempotency_key|unique"):
            await billing_session.execute(insert_sql, {
                "uid": user_id, "key": idem_key, "now": now,
            })
            await billing_session.commit()

        await billing_session.rollback()
