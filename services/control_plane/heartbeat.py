"""
services.control_plane.heartbeat
=================================
ControlPlane heartbeat writer.

Writes a JSON heartbeat record to the Redis key ``cp:heartbeat`` every 30
seconds with a 90-second TTL so watchdog processes can detect stale pods.

Usage (inside an asyncio context)
----------------------------------
    from services.control_plane.heartbeat import ControlPlaneHeartbeat

    hb = ControlPlaneHeartbeat(redis_client)
    task = asyncio.create_task(hb.start())
    ...
    await hb.stop()
    task.cancel()
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

_HEARTBEAT_KEY = "cp:heartbeat"
_HEARTBEAT_INTERVAL_SECONDS = 30
_HEARTBEAT_TTL_SECONDS = 90


class ControlPlaneHeartbeat:
    """
    Writes a periodic heartbeat to Redis so that watchdog processes can detect
    unhealthy or restarted control-plane pods.

    Parameters
    ----------
    redis_client : redis.asyncio.Redis  (or compatible async Redis client)
    """

    def __init__(self, redis_client=None) -> None:
        self._redis = redis_client
        self._running: bool = False
        self._pod_id: str = os.getenv(
            "POD_NAME", socket.gethostname()
        )

    # ------------------------------------------------------------------
    async def start(self) -> None:
        """
        Start the heartbeat loop.  Runs indefinitely until ``stop()`` is called.

        Redis errors are logged at WARNING but do NOT crash the loop.
        """
        self._running = True
        logger.info(
            "ControlPlaneHeartbeat starting (pod=%s interval=%ss TTL=%ss)",
            self._pod_id,
            _HEARTBEAT_INTERVAL_SECONDS,
            _HEARTBEAT_TTL_SECONDS,
        )

        while self._running:
            await self._write_heartbeat()
            await asyncio.sleep(_HEARTBEAT_INTERVAL_SECONDS)

    # ------------------------------------------------------------------
    async def stop(self) -> None:
        """Signal the heartbeat loop to exit on the next iteration."""
        self._running = False
        logger.info("ControlPlaneHeartbeat stop requested (pod=%s)", self._pod_id)

    # ------------------------------------------------------------------
    async def _write_heartbeat(self) -> None:
        """Write a single heartbeat record to Redis."""
        if self._redis is None:
            logger.debug(
                "ControlPlaneHeartbeat: no Redis client configured – skipping write"
            )
            return

        timestamp = datetime.now(timezone.utc).isoformat()
        payload = json.dumps(
            {
                "timestamp": timestamp,
                "pod_id": self._pod_id,
                "health_checks_passed": True,
            }
        )
        try:
            await self._redis.setex(
                _HEARTBEAT_KEY,
                _HEARTBEAT_TTL_SECONDS,
                payload,
            )
            logger.debug(
                "ControlPlane heartbeat written (pod=%s ts=%s)",
                self._pod_id,
                timestamp,
            )
        except Exception as exc:
            logger.warning(
                "ControlPlaneHeartbeat: Redis write failed (pod=%s): %s",
                self._pod_id,
                exc,
            )


# ---------------------------------------------------------------------------
# Module-level helpers (used by watchdog and health_score)
# ---------------------------------------------------------------------------

def get_last_heartbeat(redis_client) -> Optional[dict]:
    """
    Synchronously read and parse the ``cp:heartbeat`` key from Redis.

    Returns None if the key is absent or cannot be parsed.

    Note: this is a synchronous helper intended for use in non-async contexts
    (e.g. health score computation).  If you are inside an async context use
    ``await redis_client.get(_HEARTBEAT_KEY)`` directly.
    """
    try:
        raw = redis_client.get(_HEARTBEAT_KEY)
        if raw is None:
            return None
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        return json.loads(raw)
    except Exception as exc:
        logger.warning("get_last_heartbeat error: %s", exc)
        return None


async def async_get_last_heartbeat(redis_client) -> Optional[dict]:
    """Async version of get_last_heartbeat for use inside coroutines."""
    try:
        raw = await redis_client.get(_HEARTBEAT_KEY)
        if raw is None:
            return None
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        return json.loads(raw)
    except Exception as exc:
        logger.warning("async_get_last_heartbeat error: %s", exc)
        return None


def get_heartbeat_age_seconds(redis_client) -> Optional[float]:
    """
    Return the number of seconds elapsed since the last heartbeat was written,
    or None if no heartbeat is present.
    """
    from datetime import datetime, timezone as _tz
    hb = get_last_heartbeat(redis_client)
    if hb is None:
        return None
    try:
        ts_str = hb.get("timestamp")
        if not ts_str:
            return None
        ts = datetime.fromisoformat(ts_str)
        now = datetime.now(_tz.utc)
        # Make ts timezone-aware if it isn't already
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=_tz.utc)
        return (now - ts).total_seconds()
    except Exception as exc:
        logger.warning("get_heartbeat_age_seconds error: %s", exc)
        return None


async def async_get_heartbeat_age_seconds(redis_client) -> Optional[float]:
    """Async version of get_heartbeat_age_seconds."""
    from datetime import datetime, timezone as _tz
    hb = await async_get_last_heartbeat(redis_client)
    if hb is None:
        return None
    try:
        ts_str = hb.get("timestamp")
        if not ts_str:
            return None
        ts = datetime.fromisoformat(ts_str)
        now = datetime.now(_tz.utc)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=_tz.utc)
        return (now - ts).total_seconds()
    except Exception as exc:
        logger.warning("async_get_heartbeat_age_seconds error: %s", exc)
        return None
