"""
Prototype Redis Streams-based QueueManager.

This module provides a minimal proof-of-concept replacement for list-based
enqueue/dequeue semantics using Redis Streams (XADD, XGROUP, XREADGROUP).

Important: This is a prototype. Do not wire into production without testing.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any, Dict, Optional
from observability.sdk import get_tracer
from observability.instruments import redis_stream_span, record_dlq_event

logger = logging.getLogger(__name__)

STREAM_KEY = os.getenv("STREAM_QUEUE_KEY", "stream:prompt_jobs")
GROUP_NAME = os.getenv("STREAM_GROUP", "prompt_jobs_group")
CONSUMER_PREFIX = os.getenv("STREAM_CONSUMER_PREFIX", "consumer-")
DLQ_STREAM = os.getenv("STREAM_DLQ", "stream:dlq:prompt_jobs")
READ_COUNT = int(os.getenv("STREAM_READ_COUNT", "10"))
BLOCK_MS = int(os.getenv("STREAM_BLOCK_MS", "1000"))


async def _get_redis():
    try:
        from shared_state import get_redis_client
        return get_redis_client()
    except Exception:
        return None


async def ensure_group(redis):
    try:
        groups = await redis.xinfo_groups(STREAM_KEY)
        # if group exists, ignore
    except Exception:
        try:
            await redis.xgroup_create(STREAM_KEY, GROUP_NAME, id='$', mkstream=True)
            logger.info("queue_streams: created group %s on %s", GROUP_NAME, STREAM_KEY)
        except Exception as exc:
            logger.debug("queue_streams: group exists or create failed: %s", exc)


async def enqueue(payload: Dict[str, Any], tenant_id: str = 'global') -> str:
    redis = await _get_redis()
    job_id = uuid.uuid4().hex
    # include idempotency key to avoid double processing on replays
    idempotency_key = payload.get('job_id') or payload.get('id') or job_id
    entry = {
        'job_id': job_id,
        'tenant_id': tenant_id,
        'payload': json.dumps(payload),
        'enqueued_at': str(time.time()),
        'idempotency_key': idempotency_key,
    }
    if redis:
        xid = await redis.xadd(STREAM_KEY, entry)
        # trace produce
        tracer = get_tracer()
        with tracer.start_as_current_span("redis.streams.xadd") as span:
            span.set_attribute("stream", STREAM_KEY)
            span.set_attribute("job_id", xid)
            span.set_attribute("tenant.id", tenant_id)
        return xid
    # Fallback: not connected
    return job_id


async def worker_loop(consumer_id: Optional[str] = None, process_fn=None):
    redis = await _get_redis()
    if redis is None:
        raise RuntimeError('No Redis available')
    await ensure_group(redis)
    cid = consumer_id or (CONSUMER_PREFIX + uuid.uuid4().hex[:8])
    logger.info('queue_streams: consumer %s starting', cid)
    while True:
        try:
            # First, claim any stuck messages (pending > idle threshold)
            try:
                await claim_stuck_messages(redis, cid)
            except Exception:
                pass

            res = await redis.xread_group(GROUP_NAME, cid, streams={STREAM_KEY: '>'}, count=READ_COUNT, block=BLOCK_MS)
            if not res:
                # claim pending entries older than a threshold
                pending = await redis.xpending_range(STREAM_KEY, GROUP_NAME, min='-', max='+', count=10)
                for p in pending:
                    # p: (message id, consumer, idle, deliveries)
                    mid = p[0]
                    if p[2] > 60000:
                        try:
                            msgs = await redis.xclaim(STREAM_KEY, GROUP_NAME, cid, min_idle_time=60000, message_ids=[mid])
                        except Exception:
                            pass
                await asyncio.sleep(0.1)
                continue

            for stream_name, messages in res:
                for message_id, fields in messages:
                    try:
                        # Normalize fields (redis-py returns bytes keys/values)
                        def _get(f, name):
                            v = f.get(name) or f.get(name.encode())
                            return v

                        job_id = _get(fields, 'job_id')
                        if isinstance(job_id, bytes):
                            job_id = job_id.decode()
                        payload_raw = _get(fields, 'payload')
                        if isinstance(payload_raw, bytes):
                            payload_raw = payload_raw.decode()
                        payload = json.loads(payload_raw) if payload_raw else {}
                        idempotency_key = _get(fields, 'idempotency_key')
                        if isinstance(idempotency_key, bytes):
                            idempotency_key = idempotency_key.decode()

                        # deduplicate driven by idempotency_key
                        async with redis_stream_span("xread", STREAM_KEY, group=GROUP_NAME, consumer=cid, message_id=message_id):
                            if idempotency_key:
                                seen_key = f"idempotency:stream:{idempotency_key}"
                                seen = await redis.setnx(seen_key, str(time.time()))
                                if seen:
                                    # set TTL for idempotency record
                                    try:
                                        await redis.expire(seen_key, 24 * 3600)
                                    except Exception:
                                        pass
                                else:
                                    logger.info('queue_streams: skipping already-seen idempotent job %s', idempotency_key)
                                    await redis.xack(STREAM_KEY, GROUP_NAME, message_id)
                                    continue
                            if process_fn:
                                await process_fn(payload)
                            await redis.xack(STREAM_KEY, GROUP_NAME, message_id)
                    except Exception as exc:
                        logger.exception('queue_streams: processing failed for %s: %s', message_id, exc)
                        # move to DLQ stream
                        try:
                            await redis.xadd(DLQ_STREAM, {'failed_msg_id': message_id, 'error': str(exc)})
                            try:
                                record_dlq_event(STREAM_KEY, str(exc)[:256])
                            except Exception:
                                pass
                            await redis.xack(STREAM_KEY, GROUP_NAME, message_id)
                        except Exception:
                            pass
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.exception('queue_streams: worker_loop error: %s', exc)
            await asyncio.sleep(1.0)


async def claim_stuck_messages(redis, consumer_id: str, idle_threshold_ms: int = 60000):
    """Claim pending entries older than idle_threshold_ms and transfer them to this consumer.

    Uses XPENDING to find old entries and XCLAIM them for processing.
    """
    try:
        pending = await redis.xpending_range(STREAM_KEY, GROUP_NAME, min='-', max='+', count=50)
    except Exception:
        return

    to_claim = []
    for p in pending:
        message_id, owner, idle, deliveries = p
        if idle and idle >= idle_threshold_ms:
            to_claim.append(message_id)

    if not to_claim:
        return

    try:
        # XCLAIM will return messages now assigned to this consumer for reprocessing
        claimed = await redis.xclaim(STREAM_KEY, GROUP_NAME, consumer_id, min_idle_time=idle_threshold_ms, message_ids=to_claim)
        logger.info('queue_streams: claimed %d stuck messages for consumer %s', len(claimed), consumer_id)
    except Exception as exc:
        logger.debug('queue_streams: xclaim failed: %s', exc)
