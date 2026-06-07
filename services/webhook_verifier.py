"""Webhook Verification & Delivery Audit Service

Ensures:
1. HMAC signature verification (prevents tampering)
2. Idempotent webhook processing (avoid duplicate financial events)
3. Audit trail of all webhook deliveries (for compliance + debugging)

Webhook Signature Verification:
  - Razorpay: HMAC-SHA256(payload, secret_key)
  - Stripe: HMAC-SHA256(raw_body, secret)
  Both use header: X-Signature or Stripe-Signature

Replay Protection:
  - Store webhook_delivery_id in DB with timestamp
  - TTL: 24 hours (discard after that)
  - Reject if duplicate webhook_delivery_id within TTL
"""
import hashlib
import hmac
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional
import collections
import time
import threading

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import AsyncSessionLocal

logger = logging.getLogger(__name__)

class LocalReplayCache:
    """Thread-safe local in-memory fallback cache for duplicate webhook detection."""
    def __init__(self, size: int = 10000, ttl_seconds: float = 86400.0):
        self.size = size
        self.ttl = ttl_seconds
        self.cache: dict[str, float] = {}
        self.order = collections.deque()
        self.lock = threading.Lock()

    def add(self, key: str) -> bool:
        """
        Adds a key to the cache.
        Returns True if the key is new, False if it is a replay within TTL.
        """
        now = time.time()
        with self.lock:
            # Evict stale entries
            while self.order and self.cache.get(self.order[0], 0.0) < now - self.ttl:
                expired_key = self.order.popleft()
                self.cache.pop(expired_key, None)

            if key in self.cache:
                if now - self.cache[key] < self.ttl:
                    return False
            
            self.cache[key] = now
            self.order.append(key)
            if len(self.order) > self.size:
                oldest = self.order.popleft()
                self.cache.pop(oldest, None)
            return True

_local_replay_cache = LocalReplayCache()


async def verify_razorpay_signature(
    payload: str,
    signature: str,
    secret: str,
) -> bool:
    """Verify Razorpay webhook signature (HMAC-SHA256).
    
    Args:
        payload: Raw JSON body from Razorpay webhook
        signature: X-Razorpay-Signature header value
        secret: Razorpay webhook secret key
    
    Returns: True if signature is valid
    """
    expected_sig = hmac.new(
        secret.encode(),
        payload.encode(),
        hashlib.sha256,
    ).hexdigest()
    
    is_valid = hmac.compare_digest(expected_sig, signature)
    logger.debug("Razorpay signature verification: %s", "VALID" if is_valid else "INVALID")
    return is_valid


async def verify_stripe_signature(
    raw_body: bytes,
    signature: str,
    secret: str,
) -> bool:
    """Verify Stripe webhook signature.
    
    Stripe format: timestamp.signature
    signature = HMAC-SHA256(timestamp.body, secret)
    
    Args:
        raw_body: Raw request body (not JSON-decoded)
        signature: Stripe-Signature header value
        secret: Stripe webhook secret
    
    Returns: True if signature is valid
    """
    try:
        import time
        timestamp_str, sig_hex = signature.split(",")[0:2]
        timestamp_str = timestamp_str.split("=")[1]
        sig_hex = sig_hex.split("=")[1]
        
        # Enforce 5-minute clock skew check (replay mitigation)
        ts_int = int(timestamp_str)
        if abs(int(time.time()) - ts_int) > 300:
            logger.warning("Stripe signature timestamp outside tolerance window: skew=%ds", abs(int(time.time()) - ts_int))
            return False

        signed_content = f"{timestamp_str}.".encode() + raw_body
        expected_sig = hmac.new(
            secret.encode(),
            signed_content,
            hashlib.sha256,
        ).hexdigest()
        
        is_valid = hmac.compare_digest(expected_sig, sig_hex)
        logger.debug("Stripe signature verification: %s", "VALID" if is_valid else "INVALID")
        return is_valid
    except Exception as exc:
        logger.warning("Stripe signature parsing failed: %s", exc)
        return False


async def record_webhook_delivery(
    db: AsyncSession,
    provider: str,
    webhook_id: str,
    event_type: str,
    payload_hash: str,
    signature_valid: bool,
    status_code: int,
) -> bool:
    """Record webhook delivery in audit log.
    
    Returns: True if this is a new webhook (not a replay)
    Uses a dialect-agnostic INSERT-or-UPDATE pattern that works on both
    SQLite (tests) and PostgreSQL (production).
    """
    from datetime import datetime, timezone
    delivered_at = datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        # Attempt INSERT — succeeds only for the first delivery
        insert_sql = text(
            """
            INSERT INTO webhook_delivery_log 
            (provider, webhook_id, event_type, payload_hash, signature_valid, status_code,
             delivered_at, delivery_count, created_at)
            VALUES (:provider, :webhook_id, :event_type, :payload_hash, :signature_valid, :status_code,
                    :delivered_at, 1, :created_at)
            """
        )
        await db.execute(insert_sql, {
            'provider': provider,
            'webhook_id': webhook_id,
            'event_type': event_type,
            'payload_hash': payload_hash,
            'signature_valid': signature_valid,
            'status_code': status_code,
            'delivered_at': delivered_at,
            'created_at': delivered_at,
        })
        await db.commit()
        return True  # New row — first delivery

    except Exception:
        # Duplicate — update delivery count
        try:
            await db.rollback()
            update_sql = text(
                """
                UPDATE webhook_delivery_log
                SET delivery_count = delivery_count + 1,
                    last_delivered_at = :last_delivered_at
                WHERE provider = :provider AND webhook_id = :webhook_id
                """
            )
            await db.execute(update_sql, {
                'provider': provider,
                'webhook_id': webhook_id,
                'last_delivered_at': delivered_at,
            })
            await db.commit()
        except Exception as exc2:
            logger.warning("Failed to update webhook delivery: %s", exc2)
            try:
                await db.rollback()
            except Exception:
                pass
        return False  # Replay — not a new delivery


async def is_webhook_replay(
    db: AsyncSession,
    provider: str,
    webhook_id: str,
) -> bool:
    """Check if this webhook has been processed recently (replay protection).
    
    Returns: True if this is a duplicate within the TTL window
    """
    ttl_hours = 24
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=ttl_hours)).replace(tzinfo=None)
    
    sql = text(
        """
        SELECT COUNT(*) FROM webhook_delivery_log
        WHERE provider = :provider 
          AND webhook_id = :webhook_id 
          AND delivered_at > :cutoff
          AND status_code = 200
        """
    )
    result = await db.execute(sql, {
        'provider': provider,
        'webhook_id': webhook_id,
        'cutoff': cutoff,
    })
    count = result.scalar() or 0
    
    is_replay = count > 0
    if is_replay:
        logger.info("Webhook replay detected: %s:%s", provider, webhook_id)
    
    return is_replay


class WebhookVerifier:
    """High-level webhook verifier with signature checking and replay protection."""
    
    def __init__(self, razorpay_secret: Optional[str] = None, stripe_secret: Optional[str] = None):
        self.razorpay_secret = razorpay_secret
        self.stripe_secret = stripe_secret
    
    async def verify_razorpay_webhook(
        self,
        db: AsyncSession,
        payload: str,
        signature: str,
        webhook_id: str,
        event_type: str,
    ) -> tuple[bool, str]:
        """Verify a Razorpay webhook.
        
        Returns: (is_valid, reason)
        """
        if not self.razorpay_secret:
            return False, "Razorpay secret not configured"
        
        # 1. Verify HMAC signature
        payload_hash = hashlib.sha256(payload.encode()).hexdigest()
        sig_valid = await verify_razorpay_signature(payload, signature, self.razorpay_secret)
        
        if not sig_valid:
            return False, "HMAC signature verification failed"
        
        # 2. Redis-backed Distributed Replay Cache & Duplicate-Event Suppression
        redis_key = f"webhook:processed:razorpay:{webhook_id}"
        # Check local thread-safe in-memory cache fallback first
        if not _local_replay_cache.add(redis_key):
            return False, "Webhook replay detected in distributed cache (idempotent: no-op)"

        try:
            from services.redis_client_wrapper import get_redis_wrapper
            redis_wrapper = get_redis_wrapper()
            is_new = await redis_wrapper.execute(
                lambda r: r.set(redis_key, "1", ex=86400, nx=True),
                fallback_value=True
            )
            if is_new is None or is_new is False:
                return False, "Webhook replay detected in distributed cache (idempotent: no-op)"
        except Exception as exc:
            logger.warning("Failed to check Redis distributed replay cache: %s", exc)

        # 3. Check for replay in DB (fallback/consistency layer)
        is_replay = await is_webhook_replay(db, "razorpay", webhook_id)
        if is_replay:
            logger.warning("WEBHOOK_SPLIT_BRAIN_DETECTED: Local/Redis cache missed but DB flagged replay for razorpay:%s", webhook_id)
            return False, "Webhook replay detected (idempotent: no-op)"
        
        # 4. Record delivery
        await record_webhook_delivery(
            db,
            provider="razorpay",
            webhook_id=webhook_id,
            event_type=event_type,
            payload_hash=payload_hash,
            signature_valid=True,
            status_code=200,
        )
        
        return True, "OK"
    
    async def verify_stripe_webhook(
        self,
        db: AsyncSession,
        raw_body: bytes,
        signature: str,
        webhook_id: str,
        event_type: str,
    ) -> tuple[bool, str]:
        """Verify a Stripe webhook.
        
        Returns: (is_valid, reason)
        """
        if not self.stripe_secret:
            return False, "Stripe secret not configured"
        
        # 1. Verify HMAC signature
        payload_hash = hashlib.sha256(raw_body).hexdigest()
        sig_valid = await verify_stripe_signature(raw_body, signature, self.stripe_secret)
        
        if not sig_valid:
            return False, "HMAC signature verification failed"
        
        # 2. Redis-backed Distributed Replay Cache & Duplicate-Event Suppression
        redis_key = f"webhook:processed:stripe:{webhook_id}"
        # Check local thread-safe in-memory cache fallback first
        if not _local_replay_cache.add(redis_key):
            return False, "Webhook replay detected in distributed cache (idempotent: no-op)"

        try:
            from services.redis_client_wrapper import get_redis_wrapper
            redis_wrapper = get_redis_wrapper()
            is_new = await redis_wrapper.execute(
                lambda r: r.set(redis_key, "1", ex=86400, nx=True),
                fallback_value=True
            )
            if is_new is None or is_new is False:
                return False, "Webhook replay detected in distributed cache (idempotent: no-op)"
        except Exception as exc:
            logger.warning("Failed to check Redis distributed replay cache: %s", exc)

        # 3. Check for replay in DB (fallback/consistency layer)
        is_replay = await is_webhook_replay(db, "stripe", webhook_id)
        if is_replay:
            logger.warning("WEBHOOK_SPLIT_BRAIN_DETECTED: Local/Redis cache missed but DB flagged replay for stripe:%s", webhook_id)
            return False, "Webhook replay detected (idempotent: no-op)"
        
        # 4. Record delivery
        await record_webhook_delivery(
            db,
            provider="stripe",
            webhook_id=webhook_id,
            event_type=event_type,
            payload_hash=payload_hash,
            signature_valid=True,
            status_code=200,
        )
        
        return True, "OK"
