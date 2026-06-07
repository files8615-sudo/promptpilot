from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Optional

from services.queue_client import get_queue_client
from shared_state import get_queue_redis_client, redis_call

JOB_KEY_PREFIX = "v2:job"
JOB_EVENTS_LOG_PREFIX = "job_events_log"
JOB_EVENTS_CHANNEL_PREFIX = "job_events"
LEGACY_JOB_EVENTS_KEY_PREFIX = "v2:job_events"
JOB_EVENTS_SEQ_PREFIX = "job_events_seq"
JOB_CANCEL_PREFIX = "v2:job_cancel"
JOB_TTL_SECONDS = 60 * 60
JOB_EVENTS_MAX_LEN = 500


def _org_scope(org_id: int | str) -> str:
    return f"org:{org_id}"


def _validate_org_id(org_id: int | str) -> int:
    value = int(org_id)
    if value <= 0:
        raise ValueError("org_id must be a positive integer")
    return value


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _job_key(job_id: str, org_id: int | str) -> str:
    return f"{JOB_KEY_PREFIX}:{_org_scope(org_id)}:{job_id}"


def _job_events_key(job_id: str, org_id: int | str) -> str:
    return f"{JOB_EVENTS_LOG_PREFIX}:{_org_scope(org_id)}:{job_id}"


def _legacy_job_events_key(job_id: str, org_id: int | str) -> str:
    return f"{LEGACY_JOB_EVENTS_KEY_PREFIX}:{_org_scope(org_id)}:{job_id}"


def _job_events_channel(job_id: str, org_id: int | str) -> str:
    return f"{JOB_EVENTS_CHANNEL_PREFIX}:{_org_scope(org_id)}:{job_id}"


def _job_cancel_key(job_id: str, org_id: int | str) -> str:
    return f"{JOB_CANCEL_PREFIX}:{_org_scope(org_id)}:{job_id}"


def _job_events_seq_key(job_id: str, org_id: int | str) -> str:
    return f"{JOB_EVENTS_SEQ_PREFIX}:{_org_scope(org_id)}:{job_id}"


async def write_job_state(job_id: str, org_id: int | str, payload: dict[str, Any]) -> None:
    org_id = _validate_org_id(org_id)
    client = get_queue_redis_client()
    if not client:
        from shared_state import _IN_MEMORY_JOB_STATE
        _IN_MEMORY_JOB_STATE[_job_key(job_id, org_id)] = payload
        return
    await redis_call(
        "queue",
        lambda: client.set(_job_key(job_id, org_id), json.dumps(payload), ex=JOB_TTL_SECONDS),
        timeout_seconds=0.4,
        fallback=None,
    )


_APPEND_EVENT_LUA = """
local key         = KEYS[1]
local legacy_key  = KEYS[2]
local channel     = KEYS[3]
local ttl         = tonumber(ARGV[1])
local max_len     = tonumber(ARGV[2])
local raw_event   = ARGV[3]

redis.call('RPUSH', key, raw_event)
redis.call('EXPIRE', key, ttl)
redis.call('LTRIM', key, -max_len, -1)

redis.call('RPUSH', legacy_key, raw_event)
redis.call('EXPIRE', legacy_key, ttl)
redis.call('LTRIM', legacy_key, -max_len, -1)

redis.call('PUBLISH', channel, raw_event)
return 1
"""


async def append_job_event(job_id: str, org_id: int | str, payload: dict[str, Any]) -> None:
    org_id = _validate_org_id(org_id)
    client = get_queue_redis_client()
    
    key = _job_events_key(job_id, org_id)
    legacy_key = _legacy_job_events_key(job_id, org_id)
    seq_key = _job_events_seq_key(job_id, org_id)
    channel = _job_events_channel(job_id, org_id)

    if not client:
        from shared_state import _IN_MEMORY_JOB_EVENTS, _IN_MEMORY_JOB_SEQ
        event_id = _IN_MEMORY_JOB_SEQ.get(seq_key, 0)
        _IN_MEMORY_JOB_SEQ[seq_key] = event_id + 1
        event = {"job_id": job_id, "org_id": org_id, "ts": _utcnow_iso(), "event_id": event_id, **payload}
        if key not in _IN_MEMORY_JOB_EVENTS:
            _IN_MEMORY_JOB_EVENTS[key] = []
        _IN_MEMORY_JOB_EVENTS[key].append(event)
        if len(_IN_MEMORY_JOB_EVENTS[key]) > JOB_EVENTS_MAX_LEN:
            _IN_MEMORY_JOB_EVENTS[key] = _IN_MEMORY_JOB_EVENTS[key][-JOB_EVENTS_MAX_LEN:]
        return

    # Redis path: atomic sequence + Lua append
    event_id = int(
        await redis_call(
            "queue",
            lambda: client.incr(seq_key),
            timeout_seconds=0.4,
            fallback=0,
        )
        or 0
    ) - 1  # incr returns 1-based; event_id is 0-based
    event = {"job_id": job_id, "org_id": org_id, "ts": _utcnow_iso(), "event_id": event_id, **payload}
    raw_event = json.dumps(event)
    await redis_call(
        "queue",
        lambda: client.eval(
            _APPEND_EVENT_LUA,
            3,  # numkeys
            key, legacy_key, channel,  # KEYS
            str(JOB_TTL_SECONDS), str(JOB_EVENTS_MAX_LEN), raw_event,  # ARGV
        ),
        timeout_seconds=0.5,
        fallback=None,
    )


async def get_job_events_since(job_id: str, org_id: int | str, after_index: int) -> tuple[list[dict[str, Any]], int]:
    org_id = _validate_org_id(org_id)
    client = get_queue_redis_client()
    key = _job_events_key(job_id, org_id)
    if not client:
        from shared_state import _IN_MEMORY_JOB_EVENTS
        events = _IN_MEMORY_JOB_EVENTS.get(key, [])
        filtered: list[dict[str, Any]] = []
        next_cursor = after_index
        for event in events:
            event_id = int(event.get("event_id", -1))
            if event_id > after_index:
                filtered.append(event)
                next_cursor = max(next_cursor, event_id)
        return filtered, next_cursor
    key = _job_events_key(job_id, org_id)
    # CRITICAL: Must fetch ALL events and filter by event_id, not by Redis list index.
    # Reason: Redis LTRIM changes list indices but event_id values are immutable.
    # If we use list offset, LTRIM causes us to miss events with lower event_ids.
    raw_events = await redis_call("queue", lambda: client.lrange(key, 0, -1), timeout_seconds=0.5, fallback=[])
    if not raw_events:
        # Backward-compatible fallback for pre-refactor jobs.
        raw_events = await redis_call(
            "queue",
            lambda: client.lrange(_legacy_job_events_key(job_id, org_id), 0, -1),
            timeout_seconds=0.5,
            fallback=[],
        )
    if not raw_events:
        return [], after_index
    parsed = [json.loads(item) for item in raw_events]

    filtered: list[dict[str, Any]] = []
    next_cursor = after_index
    for event in parsed:
        event_id = int(event.get("event_id", -1))
        if event_id > after_index:
            filtered.append(event)
            next_cursor = max(next_cursor, event_id)
    return filtered, next_cursor


def job_events_channel(job_id: str, org_id: int | str) -> str:
    return _job_events_channel(job_id, org_id)


async def mark_job_queued(job_id: str, queue: str, requested_by: Optional[str] = None, org_id: Optional[int] = None) -> None:
    if org_id is None:
        raise ValueError("org_id is required for queued jobs")
    org_id = _validate_org_id(org_id)
    now = _utcnow_iso()
    await write_job_state(
        job_id,
        org_id,
        {
            "job_id": job_id,
            "org_id": org_id,
            "status": "queued",
            "queue": queue,
            "created_at": now,
            "requested_by": requested_by,
        },
    )
    await append_job_event(job_id, org_id, {"type": "status", "status": "queued", "queue": queue})


async def mark_job_running(job_id: str, org_id: int | str) -> None:
    org_id = _validate_org_id(org_id)
    current = await get_job_state(job_id, org_id)
    now = _utcnow_iso()
    await write_job_state(
        job_id,
        org_id,
        {
            "job_id": job_id,
            "org_id": org_id,
            "status": "running",
            "queue": current.get("queue") if current else None,
            "created_at": (current or {}).get("created_at") or now,
            "started_at": now,
            "requested_by": (current or {}).get("requested_by"),
        },
    )
    await append_job_event(job_id, org_id, {"type": "status", "status": "running", "queue": (current or {}).get("queue")})


async def mark_job_completed(job_id: str, org_id: int | str, result: dict[str, Any]) -> None:
    org_id = _validate_org_id(org_id)
    current = await get_job_state(job_id, org_id)
    await write_job_state(
        job_id,
        org_id,
        {
            "job_id": job_id,
            "org_id": org_id,
            "status": "completed",
            "queue": (current or {}).get("queue"),
            "created_at": (current or {}).get("created_at"),
            "started_at": (current or {}).get("started_at"),
            "completed_at": _utcnow_iso(),
            "result": result,
            "requested_by": (current or {}).get("requested_by"),
        },
    )
    await append_job_event(job_id, org_id, {"type": "done", "status": "completed", "result": result})


async def mark_job_failed(job_id: str, org_id: int | str, error: str) -> None:
    org_id = _validate_org_id(org_id)
    current = await get_job_state(job_id, org_id)
    await write_job_state(
        job_id,
        org_id,
        {
            "job_id": job_id,
            "org_id": org_id,
            "status": "failed",
            "queue": (current or {}).get("queue"),
            "created_at": (current or {}).get("created_at"),
            "started_at": (current or {}).get("started_at"),
            "completed_at": _utcnow_iso(),
            "error": error,
            "requested_by": (current or {}).get("requested_by"),
        },
    )
    await append_job_event(job_id, org_id, {"type": "error", "status": "failed", "error": error})


async def mark_job_canceled(job_id: str, org_id: int | str, reason: str = "canceled") -> None:
    org_id = _validate_org_id(org_id)
    current = await get_job_state(job_id, org_id)
    await write_job_state(
        job_id,
        org_id,
        {
            "job_id": job_id,
            "org_id": org_id,
            "status": "failed",
            "queue": (current or {}).get("queue"),
            "created_at": (current or {}).get("created_at"),
            "started_at": (current or {}).get("started_at"),
            "completed_at": _utcnow_iso(),
            "error": reason,
            "requested_by": (current or {}).get("requested_by"),
        },
    )
    await append_job_event(job_id, org_id, {"type": "error", "status": "failed", "error": reason})


async def get_job_state(job_id: str, org_id: int | str) -> Optional[dict[str, Any]]:
    org_id = _validate_org_id(org_id)
    client = get_queue_redis_client()
    if not client:
        from shared_state import _IN_MEMORY_JOB_STATE
        return _IN_MEMORY_JOB_STATE.get(_job_key(job_id, org_id))
    raw = await redis_call("queue", lambda: client.get(_job_key(job_id, org_id)), timeout_seconds=0.35, fallback=None)
    if not raw:
        return None
    return json.loads(raw)


async def get_job_state_for_requester(job_id: str, org_id: int | str, requested_by: str) -> Optional[dict[str, Any]]:
    """Return job state only when requester identity and org match."""
    state = await get_job_state(job_id, org_id)
    if not state:
        return None
    owner = str(state.get("requested_by") or "").strip()
    if not owner:
        return None
    if owner != str(requested_by):
        return None
    return state


async def request_job_cancellation(job_id: str, org_id: int | str) -> None:
    org_id = _validate_org_id(org_id)
    client = get_queue_redis_client()
    if not client:
        from shared_state import _IN_MEMORY_JOB_CANCEL
        _IN_MEMORY_JOB_CANCEL.add(job_id)
        await append_job_event(job_id, org_id, {"type": "status", "status": "running", "note": "cancel_requested"})
        return
    await redis_call("queue", lambda: client.set(_job_cancel_key(job_id, org_id), "1", ex=JOB_TTL_SECONDS), timeout_seconds=0.35, fallback=None)
    await append_job_event(job_id, org_id, {"type": "status", "status": "running", "note": "cancel_requested"})


async def is_job_cancellation_requested(job_id: str, org_id: int | str) -> bool:
    org_id = _validate_org_id(org_id)
    client = get_queue_redis_client()
    if not client:
        from shared_state import _IN_MEMORY_JOB_CANCEL
        return job_id in _IN_MEMORY_JOB_CANCEL
    raw = await redis_call("queue", lambda: client.get(_job_cancel_key(job_id, org_id)), timeout_seconds=0.35, fallback=None)
    return bool(raw)
