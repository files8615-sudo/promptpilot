"""
workers/webhook_streams_consumer.py
=====================================
LT-11: Redis Streams-based webhook event consumer.

Why Redis Streams instead of the current polling approach
---------------------------------------------------------
The current webhook_worker.py polls the database outbox every few seconds.
This creates:
  - Constant DB load even when there is nothing to process
  - O(N) latency: worst case = poll interval (5s)
  - No backpressure: multiple workers race on the same rows

Redis Streams provide:
  - Push-based delivery: events arrive as soon as they are published
  - Consumer group semantics: multiple consumers, no duplicates
  - Per-message acknowledgement: no orphaned events
  - PEL (Pending Entry List): automatic redelivery of failed messages
  - 0ms latency on happy path vs up to 5s polling

Architecture
------------
Producers (webhook route handlers in routers/payments.py) publish to the
stream with XADD. This consumer uses XREADGROUP in a blocking loop.
After successful processing, XACK removes the message from the PEL.

Stream key: webhooks:incoming:{provider}
Consumer group: webhook-processors
Consumer name: worker-{hostname}-{pid}

Configuration
-------------
WEBHOOK_STREAM_KEY          = webhooks:incoming       (base stream key)
WEBHOOK_CONSUMER_GROUP      = webhook-processors
WEBHOOK_BLOCK_MS            = 5000                    (blocking read timeout)
WEBHOOK_BATCH_SIZE          = 10                      (messages per batch)
WEBHOOK_MAX_RETRIES         = 5                       (before moving to DLQ)
WEBHOOK_RETRY_CLAIM_IDLE_MS = 30000                   (claim messages idle > 30s)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import time
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

# ── Configuration ────────────────────────────────────────────────────────────
_STREAM_KEY_BASE   = os.getenv("WEBHOOK_STREAM_KEY",          "webhooks:incoming")
_CONSUMER_GROUP    = os.getenv("WEBHOOK_CONSUMER_GROUP",       "webhook-processors")
_BLOCK_MS          = int(os.getenv("WEBHOOK_BLOCK_MS",         "5000"))
_BATCH_SIZE        = int(os.getenv("WEBHOOK_BATCH_SIZE",       "10"))
_MAX_RETRIES       = int(os.getenv("WEBHOOK_MAX_RETRIES",      "5"))
_CLAIM_IDLE_MS     = int(os.getenv("WEBHOOK_RETRY_CLAIM_IDLE_MS", "30000"))

_CONSUMER_NAME = f"worker-{socket.gethostname()}-{os.getpid()}"
_SUPPORTED_PROVIDERS = ("stripe", "razorpay")


# ── Redis connection ──────────────────────────────────────────────────────────

def _get_redis():
    """Return a redis-py client for stream operations."""
    import redis as _r
    url      = os.getenv("REDIS_QUEUE_URL") or os.getenv("REDIS_URL", "redis://localhost:6379/0")
    password = os.getenv("REDIS_PASSWORD") or None
    return _r.from_url(url, password=password, socket_timeout=10, socket_connect_timeout=5)


# ── Consumer group bootstrap ──────────────────────────────────────────────────

def _ensure_consumer_groups(r) -> None:
    """Create consumer groups for all supported providers if they don't exist."""
    for provider in _SUPPORTED_PROVIDERS:
        stream_key = f"{_STREAM_KEY_BASE}:{provider}"
        try:
            r.xgroup_create(stream_key, _CONSUMER_GROUP, id="$", mkstream=True)
            logger.info("Created consumer group %s on stream %s", _CONSUMER_GROUP, stream_key)
        except Exception as exc:
            if "BUSYGROUP" in str(exc):
                pass  # Group already exists — this is expected on restart
            else:
                logger.warning("Failed to create consumer group on %s: %s", stream_key, exc)


# ── Message processor ─────────────────────────────────────────────────────────

async def _process_webhook_message(
    provider: str,
    message_id: str,
    fields: dict[str, Any],
) -> bool:
    """
    Process a single webhook message. Returns True on success, False on failure.

    The raw payload is stored in the 'payload' field, signature in 'signature',
    and event type in 'event_type'.
    """
    try:
        raw_payload = fields.get(b"payload", b"").decode("utf-8", errors="replace")
        signature   = fields.get(b"signature", b"").decode("utf-8", errors="replace")
        event_type  = fields.get(b"event_type", b"unknown").decode("utf-8", errors="replace")

        logger.info(
            "webhook_stream: processing provider=%s event=%s message_id=%s",
            provider, event_type, message_id,
        )

        # Dispatch to the appropriate processor
        if provider == "stripe":
            from services.payments.webhook_processors import StripeWebhookProcessor
            processor = StripeWebhookProcessor()
            await processor.process(raw_payload.encode(), signature, event_type)
        elif provider == "razorpay":
            from services.payments.webhook_processors import RazorpayWebhookProcessor
            processor = RazorpayWebhookProcessor()
            await processor.process(raw_payload.encode(), signature, event_type)
        else:
            logger.warning("webhook_stream: unknown provider=%s; skipping message %s", provider, message_id)
            return True  # Ack unknown providers to avoid infinite redelivery

        logger.info(
            "webhook_stream: processed successfully provider=%s event=%s message_id=%s",
            provider, event_type, message_id,
        )
        return True

    except Exception as exc:
        logger.error(
            "webhook_stream: processing failed provider=%s message_id=%s error=%s",
            provider, message_id, exc,
            exc_info=True,
        )
        return False


async def _move_to_dlq(r, provider: str, message_id: str, fields: dict) -> None:
    """Move an exhausted message to the DLQ stream for manual inspection."""
    dlq_key = f"{_STREAM_KEY_BASE}:{provider}:dlq"
    try:
        dlq_payload = {
            b"original_message_id": message_id.encode(),
            b"provider": provider.encode(),
            b"failed_at": str(time.time()).encode(),
        }
        dlq_payload.update(fields)
        r.xadd(dlq_key, dlq_payload)
        r.xack(f"{_STREAM_KEY_BASE}:{provider}", _CONSUMER_GROUP, message_id)
        logger.critical(
            "webhook_stream: message_id=%s moved to DLQ %s after %d failures",
            message_id, dlq_key, _MAX_RETRIES,
        )
    except Exception as exc:
        logger.error("webhook_stream: failed to move %s to DLQ: %s", message_id, exc)


# ── Main consumer loop ────────────────────────────────────────────────────────

async def run_webhook_streams_consumer() -> None:
    """
    Async consumer loop. Runs indefinitely until cancelled.
    Processes messages from all supported provider streams using consumer groups.
    """
    r = _get_redis()
    _ensure_consumer_groups(r)

    logger.info(
        "webhook_stream: consumer %s started; watching streams for %s",
        _CONSUMER_NAME, _SUPPORTED_PROVIDERS,
    )

    stream_keys  = [f"{_STREAM_KEY_BASE}:{p}" for p in _SUPPORTED_PROVIDERS]
    provider_map = {f"{_STREAM_KEY_BASE}:{p}": p for p in _SUPPORTED_PROVIDERS}

    while True:
        try:
            # ── 1. Claim idle messages (retry orphaned messages) ───────────
            for provider in _SUPPORTED_PROVIDERS:
                stream = f"{_STREAM_KEY_BASE}:{provider}"
                try:
                    pending = r.xautoclaim(
                        stream, _CONSUMER_GROUP, _CONSUMER_NAME,
                        min_idle_time=_CLAIM_IDLE_MS,
                        start_id="0",
                        count=_BATCH_SIZE,
                    )
                    claimed_messages = pending[1] if isinstance(pending, (list, tuple)) and len(pending) > 1 else []
                    for message_id_bytes, fields in claimed_messages:
                        message_id = message_id_bytes.decode() if isinstance(message_id_bytes, bytes) else message_id_bytes
                        delivery_count = int(fields.get(b"_delivery_count", b"0")) + 1

                        if delivery_count > _MAX_RETRIES:
                            await _move_to_dlq(r, provider, message_id, fields)
                        else:
                            success = await _process_webhook_message(provider, message_id, fields)
                            if success:
                                r.xack(stream, _CONSUMER_GROUP, message_id)
                except Exception as exc:
                    if "ERR unknown command" in str(exc):
                        pass  # Redis < 6.2 doesn't have XAUTOCLAIM; skip retry sweep
                    else:
                        logger.warning("webhook_stream: xautoclaim error on %s: %s", provider, exc)

            # ── 2. Read new messages (blocking) ────────────────────────────
            reads = r.xreadgroup(
                _CONSUMER_GROUP,
                _CONSUMER_NAME,
                {k: ">" for k in stream_keys},
                count=_BATCH_SIZE,
                block=_BLOCK_MS,
            )

            if not reads:
                continue  # Timeout — no new messages; loop back

            for stream_key, messages in reads:
                stream_key_str = stream_key.decode() if isinstance(stream_key, bytes) else stream_key
                provider = provider_map.get(stream_key_str, "unknown")

                for message_id_bytes, fields in messages:
                    message_id = message_id_bytes.decode() if isinstance(message_id_bytes, bytes) else message_id_bytes
                    success = await _process_webhook_message(provider, message_id, fields)
                    if success:
                        r.xack(stream_key_str, _CONSUMER_GROUP, message_id)
                    # On failure: message stays in PEL and will be reclaimed by
                    # the xautoclaim sweep on the next iteration.

        except KeyboardInterrupt:
            logger.info("webhook_stream: consumer shutting down (KeyboardInterrupt)")
            break
        except asyncio.CancelledError:
            logger.info("webhook_stream: consumer task cancelled")
            break
        except Exception as exc:
            logger.error("webhook_stream: unexpected error in consumer loop: %s", exc, exc_info=True)
            await asyncio.sleep(5)  # Backoff before retry


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_webhook_streams_consumer())
