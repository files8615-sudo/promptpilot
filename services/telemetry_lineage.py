from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)

from config.settings import get_settings

LINEAGE_STREAM_KEY = get_settings().execution_lineage_stream


def _get_redis():
    try:
        from shared_state import get_redis_client
        return get_redis_client()
    except Exception:
        return None


async def record_execution_lineage(
    *,
    event_type: str,
    trace_id: str = "",
    request_id: str = "",
    tenant_id: str = "",
    user_id: str = "",
    parent_id: str = "",
    job_id: str = "",
    provider: str = "",
    model: str = "",
    status: str = "ok",
    payload: Optional[dict[str, Any]] = None,
) -> None:
    event = {
        "event_type": event_type,
        "trace_id": trace_id,
        "request_id": request_id,
        "tenant_id": tenant_id,
        "user_id": user_id,
        "parent_id": parent_id,
        "job_id": job_id,
        "provider": provider,
        "model": model,
        "status": status,
        "timestamp": str(time.time()),
        "payload": json.dumps(payload or {}, separators=(",", ":")),
    }

    redis = _get_redis()
    if not redis:
        logger.debug("lineage: redis unavailable for event_type=%s", event_type)
        return

    try:
        await redis.xadd(LINEAGE_STREAM_KEY, event)
    except Exception as exc:
        logger.debug("lineage: failed to persist event_type=%s: %s", event_type, exc)
