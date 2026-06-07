"""
WebSocket PubSub Fan-out via Redis

Replaces the per-connection polling loop that runs every 25 seconds.
Architecture:
  - One background subscriber task per API pod subscribes to the Redis channel.
  - When analytics data changes, any pod PUBLISHes to 'analytics:updates'.
  - The subscriber task receives the message and fans out to all connected sockets.

Benefits vs. the old polling approach:
  - O(1) publish vs. O(N × 25s) polling loops
  - No asyncio.sleep clutter in individual connections
  - Connections immediately receive updates (push model, not pull)
  - Subscriber task decouples connection management from data fetching
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import redis.asyncio as aioredis

logger = logging.getLogger(__name__)

ANALYTICS_CHANNEL = "analytics:updates"
_subscriber_task: asyncio.Task | None = None


async def publish_analytics_update(redis_client, data: dict) -> None:
    """
    Publish an analytics update to the Redis channel.
    Call this whenever analytics data changes (after a new analysis is saved, etc.).
    """
    try:
        payload = json.dumps({
            "type": "analytics_update",
            "data": data,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        await asyncio.wait_for(
            redis_client.publish(ANALYTICS_CHANNEL, payload),
            timeout=1.0,
        )
    except Exception as exc:
        logger.warning("Failed to publish analytics update: %s", exc)


async def _analytics_subscriber_loop(redis_client, ws_manager) -> None:
    """
    Long-running subscriber loop for a single API pod.
    Receives published messages and fans them out to all connected WebSocket clients.
    """
    _retry_delay = 5.0
    logger.info("Analytics PubSub subscriber started on channel '%s'", ANALYTICS_CHANNEL)
    while True:
        try:
            async with redis_client.pubsub() as pubsub:
                await pubsub.subscribe(ANALYTICS_CHANNEL)
                async for message in pubsub.listen():
                    if message["type"] != "message":
                        continue
                    try:
                        payload = message.get("data", "")
                        # Fan out to all locally connected WebSocket clients
                        await ws_manager.broadcast(payload)
                    except Exception as exc:
                        logger.warning("Fan-out failed for message: %s", exc)
        except asyncio.CancelledError:
            logger.info("Analytics PubSub subscriber cancelled -- shutting down")
            break
        except Exception as exc:
            # Downgraded to WARNING -- repeated errors when Redis is not running locally
            # fill the console and obscure real issues. Use exponential backoff.
            _retry_delay = min(_retry_delay * 2, 60)  # cap at 60s
            logger.debug(
                "Analytics PubSub subscriber error (retrying in %ds): %s",
                int(_retry_delay), exc,
            )
            await asyncio.sleep(_retry_delay)


def start_analytics_subscriber(redis_client, ws_manager) -> asyncio.Task | None:
    """
    Start the background subscriber task.
    Call this from the FastAPI lifespan startup.
    Returns the task so it can be cancelled on shutdown.
    """
    global _subscriber_task
    if redis_client is None:
        logger.warning("No Redis client -- analytics PubSub subscriber not started (using polling fallback)")
        return None

    loop = asyncio.get_event_loop()
    _subscriber_task = loop.create_task(
        _analytics_subscriber_loop(redis_client, ws_manager),
        name="analytics_pubsub_subscriber",
    )
    return _subscriber_task


def stop_analytics_subscriber() -> None:
    """Cancel the subscriber task. Call from FastAPI lifespan shutdown."""
    global _subscriber_task
    if _subscriber_task and not _subscriber_task.done():
        _subscriber_task.cancel()
        _subscriber_task = None
        logger.info("Analytics PubSub subscriber stopped")
