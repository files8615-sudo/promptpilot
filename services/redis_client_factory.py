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


_DEFAULT_URLS = {
    RedisPurpose.QUEUE: os.getenv("REDIS_QUEUE_URL", os.getenv("REDIS_URL", "redis://localhost:6379/0")),
    RedisPurpose.RATELIMIT: os.getenv("REDIS_RATELIMIT_URL", os.getenv("REDIS_URL", "redis://localhost:6379/1")),
    RedisPurpose.CACHE: os.getenv("REDIS_CACHE_URL", os.getenv("REDIS_URL", "redis://localhost:6379/2")),
    RedisPurpose.SESSION: os.getenv("REDIS_SESSION_URL", os.getenv("REDIS_URL", "redis://localhost:6379/3")),
    RedisPurpose.EVENTS: os.getenv("REDIS_EVENTS_URL", os.getenv("REDIS_URL", "redis://localhost:6379/4")),
    RedisPurpose.PUBSUB: os.getenv("REDIS_PUBSUB_URL", os.getenv("REDIS_URL", "redis://localhost:6379/5")),
}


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

    url = _DEFAULT_URLS.get(purpose)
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
