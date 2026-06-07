"""
Payment Retry Worker — Exponential Backoff Retry Orchestration

Picks up failed/pending payments from the retry queue and re-attempts capture.
Uses Redis ZSET as a priority queue ordered by next_retry_at (Unix timestamp).

Queue key: payment:retry:queue
Entry format: JSON { payment_id, provider, user_id, attempt, max_attempts, ... }

Retry schedule (exponential backoff):
  Attempt 1: +5 min
  Attempt 2: +30 min
  Attempt 3: +2 hours
  Attempt 4: +12 hours
  Attempt 5: +24 hours (final — then DLQ)

Dead Letter Queue: payment:retry:dlq (ZSET, scored by failure_time)
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Optional

logger = logging.getLogger(__name__)

RETRY_QUEUE_KEY    = "payment:retry:queue"
RETRY_DLQ_KEY      = "payment:retry:dlq"
RETRY_SCHEDULES    = [5 * 60, 30 * 60, 2 * 3600, 12 * 3600, 24 * 3600]  # seconds
MAX_RETRY_ATTEMPTS = len(RETRY_SCHEDULES)


async def enqueue_payment_retry(
    redis,
    payment_id: str,
    provider: str,
    user_id: str,
    plan_code: str,
    amount: float,
    currency: str,
    attempt: int = 0,
) -> None:
    """
    Add a payment to the retry queue with computed next_retry_at.
    Safe to call multiple times — updates score if already in queue.
    """
    if attempt >= MAX_RETRY_ATTEMPTS:
        await _send_to_dlq(redis, {
            "payment_id": payment_id, "provider": provider, "user_id": user_id,
            "plan_code": plan_code, "amount": amount, "currency": currency,
            "attempts": attempt, "reason": "max_retries_exceeded",
        })
        return

    delay = RETRY_SCHEDULES[attempt]
    next_retry_at = time.time() + delay

    entry = json.dumps({
        "payment_id": payment_id,
        "provider":   provider,
        "user_id":    user_id,
        "plan_code":  plan_code,
        "amount":     amount,
        "currency":   currency,
        "attempt":    attempt,
        "enqueued_at": time.time(),
    })

    await redis.zadd(RETRY_QUEUE_KEY, {entry: next_retry_at})
    logger.info(
        "RetryWorker: enqueued payment_id=%s provider=%s attempt=%d next_in=%ds",
        payment_id[:16], provider, attempt, delay,
    )


async def process_due_retries(redis, batch_size: int = 20) -> int:
    """
    Process all retry entries due now.
    Returns count of entries processed.
    """
    now = time.time()

    # Fetch entries with score <= now (i.e., retry time has passed)
    entries = await redis.zrangebyscore(
        RETRY_QUEUE_KEY, min=0, max=now, start=0, num=batch_size, withscores=False
    )

    if not entries:
        return 0

    processed = 0
    for raw_entry in entries:
        entry_str = raw_entry.decode() if isinstance(raw_entry, bytes) else raw_entry
        try:
            entry = json.loads(entry_str)
            success = await _attempt_payment_retry(entry)

            # Remove from queue regardless of success/failure
            await redis.zrem(RETRY_QUEUE_KEY, raw_entry)

            if success:
                logger.info(
                    "RetryWorker: payment_id=%s succeeded on attempt=%d",
                    entry["payment_id"][:16], entry["attempt"],
                )
            else:
                # Re-enqueue with incremented attempt
                await enqueue_payment_retry(
                    redis,
                    payment_id=entry["payment_id"],
                    provider=entry["provider"],
                    user_id=entry["user_id"],
                    plan_code=entry["plan_code"],
                    amount=entry["amount"],
                    currency=entry["currency"],
                    attempt=entry["attempt"] + 1,
                )
            processed += 1

        except Exception as exc:
            logger.error("RetryWorker: failed to process entry=%s: %s", entry_str[:40], exc)
            await redis.zrem(RETRY_QUEUE_KEY, raw_entry)

    return processed


async def _attempt_payment_retry(entry: dict) -> bool:
    """
    Re-attempt a single payment capture via gateway.
    Returns True if successful.
    """
    from services.payments.gateway_interface import get_gateway_router, GatewayProvider
    from decimal import Decimal

    router   = get_gateway_router()
    provider = entry["provider"]
    gateway  = router._get_gateway(
        GatewayProvider.RAZORPAY if provider == "razorpay" else GatewayProvider.STRIPE
    )

    payment_id = entry["payment_id"]
    amount     = Decimal(str(entry["amount"]))
    currency   = entry["currency"]

    try:
        result = await gateway.capture_payment(
            order_id="",
            payment_id=payment_id,
            amount=amount,
            currency=currency,
        )

        if result.success:
            # Credit user wallet
            from database.models import AsyncSessionLocal
            async with AsyncSessionLocal() as db:
                from services.payments.payment_orchestrator import get_payment_orchestrator
                orchestrator = get_payment_orchestrator()
                confirm = await orchestrator.confirm_payment(
                    db=db,
                    user_id=entry["user_id"],
                    plan_code=entry["plan_code"],
                    provider=provider,
                    provider_payment_id=payment_id,
                    amount=amount,
                    currency=currency,
                )
                await db.commit()
                return confirm.success

        return False

    except Exception as exc:
        logger.warning("RetryWorker: capture attempt failed payment=%s: %s", payment_id[:16], exc)
        return False


async def _send_to_dlq(redis, entry: dict) -> None:
    """Move a permanently failed payment to the Dead Letter Queue."""
    logger.critical(
        "RetryWorker: PAYMENT_DLQ payment_id=%s provider=%s user=%s — REQUIRES MANUAL REVIEW",
        entry.get("payment_id", "")[:16], entry.get("provider"), entry.get("user_id"),
    )
    entry["dlq_at"] = time.time()
    await redis.zadd(RETRY_DLQ_KEY, {json.dumps(entry): time.time()})
    # Production: page on-call engineer here


async def retry_worker_loop(
    redis,
    poll_interval: int = 30,
    batch_size: int = 20,
    graceful_shutdown: Optional[asyncio.Event] = None,
) -> None:
    """Main retry worker loop — polls every N seconds for due retries."""
    logger.info("RetryWorker: started (poll=%ds batch=%d)", poll_interval, batch_size)

    while True:
        if graceful_shutdown and graceful_shutdown.is_set():
            logger.info("RetryWorker: shutdown signal")
            break
        try:
            processed = await process_due_retries(redis, batch_size=batch_size)
            if processed > 0:
                logger.info("RetryWorker: processed %d retry entries", processed)
        except Exception as exc:
            logger.error("RetryWorker: loop error: %s", exc)
        await asyncio.sleep(poll_interval)
