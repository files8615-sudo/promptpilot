"""Dual-write Redis client wrapper for safe migration between Redis instances.

Provides a minimal set of commonly used commands with best-effort dual writes and
read-from-new-with-fallback-to-old semantics.
"""
from typing import Any, Optional
import asyncio
import json

from services.redis_client_factory import RedisPurpose, get_redis_client


class DualWriteRedisClient:
    def __init__(self, new_purpose: RedisPurpose, old_purpose: RedisPurpose):
        self.new = get_redis_client(new_purpose)
        self.old = get_redis_client(old_purpose)

    async def get(self, key: str) -> Optional[str]:
        # Read from new first, then fallback to old
        if self.new:
            try:
                v = await asyncio.wait_for(self.new.get(key), timeout=0.5)
                if v is not None:
                    return v
            except Exception:
                # Best-effort; fallback below
                pass
        if self.old:
            try:
                return await asyncio.wait_for(self.old.get(key), timeout=0.5)
            except Exception:
                return None
        return None

    async def set(self, key: str, value: Any, ex: Optional[int] = None) -> bool:
        # Write to both, best-effort
        tasks = []
        if self.new:
            tasks.append(self.new.set(key, value, ex=ex))
        if self.old:
            tasks.append(self.old.set(key, value, ex=ex))
        if not tasks:
            return False
        # Fire-and-forget but wait a short time for reliability
        try:
            await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=1.0)
            return True
        except Exception:
            return False

    async def lpush(self, key: str, value: Any) -> int:
        results = []
        if self.new:
            try:
                results.append(await self.new.lpush(key, value))
            except Exception:
                results.append(None)
        if self.old:
            try:
                results.append(await self.old.lpush(key, value))
            except Exception:
                results.append(None)
        # Return the new client's result if available, else old, else 0
        for r in results:
            if isinstance(r, int):
                return r
        return 0

    async def rpop(self, key: str) -> Optional[str]:
        # Consume from new first
        if self.new:
            try:
                v = await self.new.rpop(key)
                if v is not None:
                    return v
            except Exception:
                pass
        if self.old:
            try:
                return await self.old.rpop(key)
            except Exception:
                pass
        return None

    async def set_json(self, key: str, value: Any, ex: Optional[int] = None) -> bool:
        return await self.set(key, json.dumps(value), ex=ex)

    async def get_json(self, key: str) -> Optional[Any]:
        raw = await self.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except Exception:
            return raw
