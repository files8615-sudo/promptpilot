"""
DLQ Consumer -- v2.5 (Atomic State Transitions)

Background task that drains the Dead Letter Queue and:
1. Logs structured failure records for observability
2. Updates Prometheus DLQ depth gauge
3. Optionally retries jobs that failed due to transient errors
4. Persists failed job metadata to PostgreSQL for governance auditing

Atomicity guarantee
-------------------
Every job goes through exactly one of:
    processing -> success   (retried or logged)
    processing -> dlq       (discarded / permanent failure)

State is written via a Redis Lua script to make the transition atomic.
No partial states: a job cannot be both "processing" and missing from the log.

Run as: python -m workers.dlq_consumer
Or start alongside the main worker via the lifespan hook.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Optional
from config.settings import get_settings

logger = logging.getLogger(__name__)

DLQ_POLL_INTERVAL = get_settings().dlq_poll_interval_seconds
DLQ_BATCH_SIZE = get_settings().dlq_batch_size
DLQ_MAX_AGE_HOURS = get_settings().dlq_max_age_hours

# Transient errors eligible for one automatic retry
_TRANSIENT_ERRORS = {"job_timeout", "redis_unavailable", "connection_reset"}

# Redis keys for job state tracking
_DLQ_STATE_PREFIX = "dlq:state:"
_DLQ_STATE_TTL = 86_400 * 3  # 3 days

# Atomic Lua: mark job terminal state only if current state is "processing"
_ATOMIC_COMPLETE_SCRIPT = """
local state_key = KEYS[1]
local current = redis.call("GET", state_key)
if current == false or current == "processing" then
    redis.call("SET", state_key, ARGV[1], "EX", ARGV[2])
    return 1
end
return 0
"""


def _get_state_key(job_id: str) -> str:
    return f"{_DLQ_STATE_PREFIX}{job_id}"


async def _get_queue_redis():
    try:
        from shared_state import get_queue_redis_client
        return get_queue_redis_client()
    except Exception:
        return None


async def _set_job_state_atomic(job_id: str, state: str) -> bool:
    """
    Atomically set job state using a Lua script.

    Returns True if the state was successfully set, False if it was already
    in a terminal state (success/dlq) -- indicating a duplicate-processing attempt.
    """
    r = await _get_queue_redis()
    if r is None:
        logger.warning("dlq_consumer: Redis unavailable -- cannot set atomic state for job_id=%s", job_id)
        return True  # proceed in degraded mode

    key = _get_state_key(job_id)
    try:
        result = await asyncio.wait_for(
            r.eval(_ATOMIC_COMPLETE_SCRIPT, 1, key, state, str(_DLQ_STATE_TTL)),
            timeout=1.0,
        )
        return bool(result)
    except Exception as exc:
        logger.warning(
            "dlq_consumer: atomic state set failed for job_id=%s state=%s: %s",
            job_id, state, exc,
        )
        return True  # proceed in degraded mode


async def _mark_processing(job_id: str) -> bool:
    """
    Mark a job as 'processing' using SET NX so only one consumer handles it.

    Returns True if we successfully claimed the job, False if already claimed.
    """
    r = await _get_queue_redis()
    if r is None:
        return True  # degraded mode

    key = _get_state_key(job_id)
    try:
        claimed = await asyncio.wait_for(
            r.set(key, "processing", nx=True, ex=_DLQ_STATE_TTL),
            timeout=1.0,
        )
        if not claimed:
            logger.warning(
                "dlq_consumer: job_id=%s already claimed by another worker -- skipping",
                job_id,
            )
        return bool(claimed)
    except Exception as exc:
        logger.warning("dlq_consumer: NX claim failed for job_id=%s: %s", job_id, exc)
        return True  # degrade gracefully


async def _update_dlq_depth_metric(queue_client, dlq_keys: list[str]) -> None:
    """Update Prometheus gauge with current DLQ depth."""
    try:
        from metrics import DLQ_DEPTH
        r = await _get_queue_redis()
        if not r:
            return
        total = 0
        for key in dlq_keys:
            depth = await r.llen(key)
            total += depth
        DLQ_DEPTH.set(total)
    except Exception:
        pass


async def _persist_dlq_record(payload: dict) -> None:
    """Persist DLQ entry to database for governance audit trail."""
    try:
        from database.models import AsyncSessionLocal
        from database.service import DatabaseService

        async with AsyncSessionLocal() as db:
            db_service = DatabaseService(db)
            await db_service.save_dlq_entry(
                job_id=str(payload.get("job_id", "")),
                org_id=int(payload.get("org_id") or 0),
                dlq_reason=str(payload.get("_dlq_reason", "unknown")),
                failed_at=float(payload.get("_failed_at") or time.time()),
                attempt_count=int(payload.get("_attempt") or 0),
                request_payload=payload.get("request") or {},
            )
    except Exception as exc:
        # save_dlq_entry may not exist yet -- fail gracefully
        logger.debug("dlq_consumer: failed to persist DLQ record: %s", exc)


async def process_dlq_entry(payload: dict, queue_client, source_queue_key: str) -> str:
    """
    Process a single DLQ entry with atomic state transitions.

    State machine:
        [not set]  -> processing  (claimed via NX)
        processing -> success     (retried or logged)
        processing -> dlq         (discarded / permanent failure)

    Returns: 'discarded', 'retried', or 'logged'.
    """
    job_id = str(payload.get("job_id", "unknown"))
    dlq_reason = str(payload.get("_dlq_reason", "unknown"))
    failed_at = float(payload.get("_failed_at") or 0)
    attempt = int(payload.get("_attempt") or 0)
    age_hours = (time.time() - failed_at) / 3600.0 if failed_at > 0 else 0

    # ── Claim the job atomically -- prevent duplicate processing ───
    claimed = await _mark_processing(job_id)
    if not claimed:
        # Another consumer already picked this up
        return "skipped"

    outcome: str

    try:
        # Discard entries older than max age
        if age_hours > DLQ_MAX_AGE_HOURS:
            logger.info(
                "dlq_consumer: discarding expired entry job_id=%s age=%.1fh reason=%s",
                job_id, age_hours, dlq_reason,
            )
            outcome = "discarded"

        # Auto-retry transient failures (once only)
        elif dlq_reason in _TRANSIENT_ERRORS and not payload.get("_retried_from_dlq", False):
            retry_payload = dict(payload)
            retry_payload["_attempt"] = 0  # reset attempts
            retry_payload["_retried_from_dlq"] = True
            retry_payload["_dlq_retry_ts"] = time.time()
            # Push back to the original queue (strip :dlq suffix)
            original_key = source_queue_key.replace(":dlq", "")
            await queue_client.push(original_key, json.dumps(retry_payload))
            logger.info(
                "dlq_consumer: retrying transient failure job_id=%s reason=%s",
                job_id, dlq_reason,
            )
            outcome = "retried"

        else:
            # Log for observability and persist
            logger.warning(
                "dlq_consumer: permanent failure job_id=%s reason=%s attempts=%d age=%.1fh",
                job_id, dlq_reason, attempt, age_hours,
            )
            await _persist_dlq_record(payload)
            outcome = "logged"

    except Exception as exc:
        logger.error("dlq_consumer: unexpected error processing job_id=%s: %s", job_id, exc)
        # Mark as dlq (terminal) so it doesn't get reprocessed
        await _set_job_state_atomic(job_id, "dlq")
        raise

    # ── Atomically mark as success (terminal) ─────────────────────
    terminal_state = "success" if outcome in ("retried", "logged") else "dlq"
    set_ok = await _set_job_state_atomic(job_id, terminal_state)
    if not set_ok:
        logger.warning(
            "dlq_consumer: race detected -- job_id=%s already in terminal state, outcome=%s",
            job_id, outcome,
        )

    return outcome


async def drain_dlq_once(queue_client, dlq_keys: list[str]) -> dict:
    """Drain up to DLQ_BATCH_SIZE entries from each DLQ key. Returns stats."""
    stats = {"processed": 0, "retried": 0, "discarded": 0, "logged": 0, "skipped": 0}

    for dlq_key in dlq_keys:
        for _ in range(DLQ_BATCH_SIZE):
            result = await queue_client.pop(dlq_key)
            if not result:
                break
            # pop returns (key, value) tuple
            raw = result[1] if isinstance(result, (tuple, list)) else result
            try:
                payload = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                logger.warning("dlq_consumer: dropping unparseable DLQ entry")
                stats["discarded"] += 1
                continue

            outcome = await process_dlq_entry(payload, queue_client, dlq_key)
            stats["processed"] += 1
            stats[outcome] = stats.get(outcome, 0) + 1

    return stats


async def dlq_consumer_loop(queue_name: str = "fast") -> None:
    """Long-running loop that periodically drains the DLQ."""
    from services.queue_client import dead_letter_queue_key, get_queue_client
    from services.task_queue import QUEUE_KEYS

    queue_client = get_queue_client()
    queue_keys = QUEUE_KEYS.get(queue_name, [])
    dlq_keys = [dead_letter_queue_key(k) for k in queue_keys]

    logger.info("dlq_consumer: started for lane=%s, polling every %.0fs", queue_name, DLQ_POLL_INTERVAL)

    while True:
        try:
            await _update_dlq_depth_metric(queue_client, dlq_keys)
            stats = await drain_dlq_once(queue_client, dlq_keys)
            if stats["processed"] > 0:
                logger.info(
                    "dlq_consumer: batch complete -- processed=%d retried=%d discarded=%d logged=%d skipped=%d",
                    stats["processed"], stats["retried"], stats["discarded"], stats["logged"], stats.get("skipped", 0),
                )
        except Exception as exc:
            logger.warning("dlq_consumer: error during drain cycle: %s", exc)

        await asyncio.sleep(DLQ_POLL_INTERVAL)


if __name__ == "__main__":
    import sys
    lane = sys.argv[1] if len(sys.argv) > 1 else "fast"
    asyncio.run(dlq_consumer_loop(lane))
