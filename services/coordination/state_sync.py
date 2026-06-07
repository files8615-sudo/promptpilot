"""
StateSync: Cross-region state synchronization using Redis as a shared KV store.
In production, this can be upgraded to NATS JetStream KV for stronger consistency.
Used for: active workflow IDs, escalation state, per-tenant policy versions.
"""
import json
import logging
import os
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class StateSync:
    """
    Cross-region shared state using Redis GET/SET with optional TTL.

    Key operations:
    - put(key, value): Write a value with optional expiry
    - get(key): Read a value (None if missing/expired)
    - delete(key): Remove a key
    - get_all(): Scan all keys in this bucket

    Usage::

        sync = StateSync(bucket="escalations")
        await sync.put("esc-123", {"status": "pending", "risk": "critical"}, ttl_sec=3600)
        state = await sync.get("esc-123")
    """

    def __init__(self, bucket: str, redis_client=None):
        self.bucket = bucket
        self._redis = redis_client

    async def _get_redis(self):
        if self._redis is not None:
            return self._redis
        try:
            import redis.asyncio as aioredis
            url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
            self._redis = aioredis.from_url(url, decode_responses=True)
            return self._redis
        except Exception as exc:
            logger.error(f"StateSync: Cannot connect to Redis: {exc}")
            return None

    def _redis_key(self, key: str) -> str:
        return f"statesync:{self.bucket}:{key}"

    async def put(self, key: str, value: Any, ttl_sec: Optional[int] = None) -> bool:
        """Store a value. Optionally expires after ttl_sec seconds."""
        redis = await self._get_redis()
        if redis is None:
            return False
        try:
            payload = json.dumps({"value": value, "updated_at": time.time()})
            if ttl_sec:
                await redis.setex(self._redis_key(key), ttl_sec, payload)
            else:
                await redis.set(self._redis_key(key), payload)
            return True
        except Exception as exc:
            logger.error(f"StateSync.put({key}): {exc}")
            return False

    async def get(self, key: str) -> Optional[Any]:
        """Retrieve a stored value, or None if not found/expired."""
        redis = await self._get_redis()
        if redis is None:
            return None
        try:
            raw = await redis.get(self._redis_key(key))
            if raw is None:
                return None
            return json.loads(raw).get("value")
        except Exception as exc:
            logger.error(f"StateSync.get({key}): {exc}")
            return None

    async def delete(self, key: str) -> bool:
        """Remove a key from the state store."""
        redis = await self._get_redis()
        if redis is None:
            return False
        try:
            await redis.delete(self._redis_key(key))
            return True
        except Exception as exc:
            logger.error(f"StateSync.delete({key}): {exc}")
            return False

    async def get_all(self) -> Dict[str, Any]:
        """Get all key-value pairs in this bucket (scans Redis by prefix)."""
        redis = await self._get_redis()
        if redis is None:
            return {}
        try:
            pattern = f"statesync:{self.bucket}:*"
            keys = await redis.keys(pattern)
            result = {}
            for full_key in keys:
                raw = await redis.get(full_key)
                if raw:
                    short_key = full_key.replace(f"statesync:{self.bucket}:", "", 1)
                    result[short_key] = json.loads(raw).get("value")
            return result
        except Exception as exc:
            logger.error(f"StateSync.get_all(): {exc}")
            return {}
