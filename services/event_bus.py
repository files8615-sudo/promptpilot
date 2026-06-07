"""
Event Bus -- System Nervous System
===================================
Redis Streams-backed event bus that drives real-time synchronization
across all clients (Web, VS Code, Browser Extension).

ARCHITECTURE:
  Backend pipeline -> publish_event() -> Redis Streams
                                     -> Redis PubSub (real-time channel)
  WebSocket Gateway -> subscribes to tenant channel -> pushes to clients

AUTHORITATIVE EVENT ENVELOPE (all events):
  {
    "event_id":    str,      # Redis Stream ID -- authoritative cursor (e.g. "1746000000000-0")
    "type":        str,      # e.g. "roi.updated", "analysis.completed"
    "tenant_id":   str,
    "user_id":     str | None,
    "analysis_id": str | None,
    "ts":          int,      # Unix epoch milliseconds (for latency measurement)
    "timestamp":   float,    # Unix epoch seconds (legacy compat)
    "payload":     dict      # event-specific data
  }

CURSOR CONTRACT:
  - Clients MUST persist last_event_id per tenant
  - On reconnect: send last_event_id -> server replays from that point
  - Clients MUST apply idempotency: skip events where event_id <= last_event_id

STREAM KEY:   events:stream:{tenant_id}
PUBSUB CHAN:  events:live:{tenant_id}
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Optional

from shared_state import get_queue_redis_client, redis_call

logger = logging.getLogger(__name__)

# ── Event type constants ──────────────────────────────────────────────────────
EVT_ROI_UPDATED          = "roi.updated"
EVT_ANALYSIS_COMPLETED   = "analysis.completed"
EVT_CACHE_HIT            = "cache.hit"
EVT_CACHE_MISS           = "cache.miss"
EVT_HISTORY_UPDATED      = "history.updated"
EVT_SESSION_UPDATED      = "user.session.updated"
EVT_SESSION_REVOKED      = "user.session.revoked"
EVT_PLAN_UPGRADED        = "user.plan.upgraded"
EVT_CONSISTENCY_VIOLATION = "consistency.violation"
EVT_SCHEMA_VIOLATION     = "schema.violation"

# Redis list for failed realtime publishes (processed by background reconciler)
_NOTIFY_DLQ_KEY = "events:notify:dlq"

# Stream retention: keep last 1000 events per tenant (MAXLEN ~)
_STREAM_MAXLEN = 1000
# PubSub channel prefix for real-time delivery
_PUBSUB_PREFIX = "events:live:"
# Stream key prefix for durable event log
_STREAM_PREFIX = "events:stream:"


def _stream_key(tenant_id: str) -> str:
    return f"{_STREAM_PREFIX}{tenant_id}"


def _pubsub_channel(tenant_id: str) -> str:
    return f"{_PUBSUB_PREFIX}{tenant_id}"


def _build_event(
    event_type: str,
    tenant_id: str,
    payload: dict[str, Any],
    user_id: Optional[str] = None,
    analysis_id: Optional[str] = None,
) -> dict[str, Any]:
    now_ms = int(time.time() * 1000)
    return {
        # event_id is injected AFTER xadd returns the stream entry ID
        "event_id": "",          # placeholder; set by publish_event after xadd
        "type": event_type,
        "tenant_id": tenant_id,
        "user_id": user_id,
        "analysis_id": analysis_id,
        "ts": now_ms,            # authoritative epoch ms for latency measurement
        "timestamp": now_ms / 1000.0,  # legacy compat (epoch seconds)
        "payload": payload,
    }


async def publish_event(
    event_type: str,
    tenant_id: str,
    payload: dict[str, Any],
    user_id: Optional[str] = None,
    analysis_id: Optional[str] = None,
) -> bool:
    """
    Publish an event to both Redis Streams (durable) and PubSub (real-time).

    AUTHORITATIVE CURSOR: The Redis stream entry_id is injected into the event
    as `event_id` AFTER xadd returns. This means clients always have an exact,
    monotonic cursor to request catch-up replay from.

    Returns True if at least one delivery succeeded.
    Falls back gracefully: if Redis is unavailable, logs and returns False
    without affecting the calling request path.
    """
    r = get_queue_redis_client()
    if r is None:
        logger.debug("event_bus: Redis unavailable, skipping event %s", event_type)
        return False

    event = _build_event(event_type, tenant_id, payload, user_id, analysis_id)

    ok = False
    stream_entry_id: str = ""
    try:
        # 1. Append to durable stream -- captures authoritative event_id
        stream_key = _stream_key(tenant_id)
        raw_id = await asyncio.wait_for(
            r.xadd(stream_key, {"data": json.dumps(event, default=str)}, maxlen=_STREAM_MAXLEN, approximate=True),
            timeout=0.3,
        )
        # raw_id is bytes or str depending on redis-py version
        stream_entry_id = raw_id.decode() if isinstance(raw_id, bytes) else str(raw_id)
        event["event_id"] = stream_entry_id  # inject authoritative cursor
        ok = True
    except Exception as exc:
        logger.warning("event_bus: stream append failed for %s: %s", event_type, exc)

    # Serialize AFTER injecting event_id so PubSub carries the cursor too
    serialized = json.dumps(event, default=str)

    try:
        # 2. Publish to PubSub for real-time WebSocket delivery (<100ms)
        channel = _pubsub_channel(tenant_id)
        await asyncio.wait_for(r.publish(channel, serialized), timeout=0.3)
        ok = True
    except Exception as exc:
        logger.warning("event_bus: pubsub publish failed for %s: %s", event_type, exc)

    if ok:
        logger.debug("event_bus: published %s event_id=%s tenant=%s", event_type, stream_entry_id, tenant_id)
    return ok


async def publish_roi_updated(
    tenant_id: str,
    user_id: str,
    analysis_id: str,
    roi_metrics: dict[str, Any],
    source: str = "web",
) -> bool:
    """Convenience: publish roi.updated event after analysis completes."""
    return await publish_event(
        EVT_ROI_UPDATED,
        tenant_id,
        payload={
            "roi_metrics": roi_metrics,
            "source": source,
        },
        user_id=user_id,
        analysis_id=analysis_id,
    )


async def publish_cache_event(
    tenant_id: str,
    prompt_hash: str,
    hit: bool,
    source: str = "user",
    user_id: Optional[str] = None,
) -> bool:
    """Convenience: publish cache.hit or cache.miss event."""
    return await publish_event(
        EVT_CACHE_HIT if hit else EVT_CACHE_MISS,
        tenant_id,
        payload={"prompt_hash": prompt_hash, "source": source},
        user_id=user_id,
    )


async def publish_history_updated(
    tenant_id: str,
    user_id: str,
    item_summary: dict[str, Any],
) -> bool:
    """Convenience: notify all clients that history has a new entry."""
    return await publish_event(
        EVT_HISTORY_UPDATED,
        tenant_id,
        payload={"item": item_summary},
        user_id=user_id,
    )


async def publish_plan_upgraded(
    user_id: int | str,
    plan_code: str,
    subscription_version: int = 0,
    tenant_id: Optional[str] = None,
) -> bool:
    """
    Durable + realtime plan activation notification via events:stream + events:live.

    Uses user_id as tenant_id when no org context is available (B2C default).
    """
    uid = str(user_id)
    tid = tenant_id or uid
    payload = {
        "event": EVT_PLAN_UPGRADED,
        "version": "2.0",
        "plan": plan_code,
        "plan_code": plan_code,
        "is_pro": plan_code not in ("free",),
        "subscription_version": subscription_version,
    }
    ok = await publish_event(
        EVT_PLAN_UPGRADED,
        tid,
        payload=payload,
        user_id=uid,
    )
    if not ok:
        await enqueue_notify_dlq(tid, uid, payload)
    return ok


async def enqueue_notify_dlq(
    tenant_id: str,
    user_id: str,
    payload: dict[str, Any],
) -> None:
    """Persist failed realtime publishes for background retry."""
    r = get_queue_redis_client()
    if r is None:
        logger.warning("event_bus: cannot enqueue notify DLQ — Redis unavailable")
        return
    try:
        entry = {
            "tenant_id": tenant_id,
            "user_id": user_id,
            "type": payload.get("event") or EVT_PLAN_UPGRADED,
            "payload": payload,
            "ts": int(time.time() * 1000),
        }
        await asyncio.wait_for(
            r.lpush(_NOTIFY_DLQ_KEY, json.dumps(entry, default=str)),
            timeout=0.3,
        )
    except Exception as exc:
        logger.warning("event_bus: notify DLQ enqueue failed: %s", exc)


async def publish_consistency_violation(
    tenant_id: str,
    user_id: str,
    field: str,
    ui_value: Any,
    api_value: Any,
    source: str,
) -> None:
    """Log a UI↔backend mismatch for monitoring."""
    logger.warning(
        "consistency_violation: tenant=%s user=%s field=%s ui=%s api=%s source=%s",
        tenant_id, user_id, field, ui_value, api_value, source,
    )
    await publish_event(
        EVT_CONSISTENCY_VIOLATION,
        tenant_id,
        payload={
            "field": field,
            "ui_value": ui_value,
            "api_value": api_value,
            "source": source,
        },
        user_id=user_id,
    )


async def read_stream_events(
    tenant_id: str,
    last_id: str = "0-0",
    count: int = 50,
    block_ms: int = 0,
) -> list[dict[str, Any]]:
    """
    Read events from a tenant's durable stream.

    CURSOR SEMANTICS:
      last_id="0-0"           -> read from the beginning of the stream
      last_id="1746000000000-0" -> read events AFTER this ID (exclusive)

    Each returned event includes:
      event["event_id"]    = Redis stream entry ID (authoritative cursor)
      event["_stream_id"]  = same value (backward compat)
    """
    r = get_queue_redis_client()
    if r is None:
        return []
    try:
        stream_key = _stream_key(tenant_id)
        results = await asyncio.wait_for(
            r.xread({stream_key: last_id}, count=count, block=block_ms),
            timeout=max(1.0, block_ms / 1000 + 0.5),
        )
        events = []
        if results:
            for _key, entries in results:
                for entry_id, fields in entries:
                    try:
                        raw_id = entry_id.decode() if isinstance(entry_id, bytes) else str(entry_id)
                        event = json.loads(fields.get("data") or "{}")
                        # Inject/overwrite authoritative cursor fields
                        event["event_id"] = raw_id
                        event["_stream_id"] = raw_id   # backward compat
                        events.append(event)
                    except (json.JSONDecodeError, Exception):
                        pass
        return events
    except Exception as exc:
        logger.warning("event_bus: read_stream_events failed: %s", exc)
        return []


async def xread_range(
    tenant_id: str,
    start_id: str = "-",
    end_id: str = "+",
    count: int = 100,
) -> list[dict[str, Any]]:
    """
    Read a bounded range of events using XRANGE (exclusive-start, inclusive-end).
    Useful for complete history scans and audit log queries.

    start_id="-" means from the very beginning.
    end_id="+"   means to the very end.
    """
    r = get_queue_redis_client()
    if r is None:
        return []
    try:
        stream_key = _stream_key(tenant_id)
        entries = await asyncio.wait_for(
            r.xrange(stream_key, min=start_id, max=end_id, count=count),
            timeout=1.0,
        )
        events = []
        for entry_id, fields in (entries or []):
            try:
                raw_id = entry_id.decode() if isinstance(entry_id, bytes) else str(entry_id)
                event = json.loads(fields.get("data") or "{}")
                event["event_id"] = raw_id
                event["_stream_id"] = raw_id
                events.append(event)
            except Exception:
                pass
        return events
    except Exception as exc:
        logger.warning("event_bus: xread_range failed tenant=%s: %s", tenant_id, exc)
        return []
