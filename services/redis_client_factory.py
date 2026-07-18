"""Purpose-segregated Redis client factory.

Provides a simple cached factory for getting async Redis clients per-purpose.
Environment variables control endpoint URLs. Uses `redis.asyncio` from redis-py.
"""
from enum import Enum
import os
from typing import Dict, Optional

import redis.asyncio as aioredis


class RedisPurpose(Enum):
    QUEUE = "QUEUE"
    RATELIMIT = "RATELIMIT"
    CACHE = "CACHE"
    SESSION = "SESSION"
    EVENTS = "EVENTS"
    PUBSUB = "PUBSUB"


from config.settings import get_settings


_clients: Dict[RedisPurpose, aioredis.Redis] = {}


def _create_client(url: str, *, decode_responses: bool = False) -> aioredis.Redis:
    return aioredis.from_url(url, decode_responses=decode_responses)


def get_redis_client(purpose: RedisPurpose) -> Optional[aioredis.Redis]:
    """Return a cached Redis client for the given purpose.

    This is a lightweight factory intended for use across the codebase. It
    does not automatically handle clustering or sentinel; for that, callers
    should provide a full connection URL via env vars.
    """
    try:
        from services.coordination.complexity_elision import is_minimal_mode, ComplexityElisionManager
        if is_minimal_mode():
            return ComplexityElisionManager.get_shared_redis()
    except Exception:
        pass

    if purpose in _clients:
        return _clients[purpose]

    settings = get_settings()
    redis_url = settings.redis_url or "redis://localhost:6379/0"
    urls = {
        RedisPurpose.QUEUE: settings.redis_queue_url or redis_url,
        RedisPurpose.RATELIMIT: settings.redis_ratelimit_url or redis_url,
        RedisPurpose.CACHE: settings.redis_cache_url or redis_url,
        RedisPurpose.SESSION: settings.redis_session_url or redis_url,
        RedisPurpose.EVENTS: settings.redis_events_url or redis_url,
        RedisPurpose.PUBSUB: settings.redis_pubsub_url or redis_url,
    }
    url = urls.get(purpose)
    if not url:
        return None

    # For cache/strings we want text responses; for queues/events we may keep raw bytes
    decode = purpose in {RedisPurpose.CACHE, RedisPurpose.SESSION}
    client = _create_client(url, decode_responses=decode)
    _clients[purpose] = client
    return client


async def close_all_clients() -> None:
    """Close all created Redis clients."""
    for c in list(_clients.values()):
        try:
            await c.close()
        except Exception:
            pass
    _clients.clear()
