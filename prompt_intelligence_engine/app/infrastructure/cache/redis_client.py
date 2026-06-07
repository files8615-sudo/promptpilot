from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import redis.asyncio as redis

from prompt_intelligence_engine.app.core.config import AppConfig


class RedisClient:
    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._client: redis.Redis[str] | None = None

    async def connect(self) -> None:
        if self._client is None:
            try:
                self._client = redis.from_url(self._config.redis_url, decode_responses=True)
                await self._client.ping()
            except Exception:
                self._client = None

    async def get(self, key: str) -> dict[str, Any] | None:
        if self._client is None:
            return None
        raw = await self._client.get(key)
        return json.loads(raw) if raw else None

    async def set(self, key: str, value: dict[str, Any], ttl_seconds: int | None = None) -> bool:
        if self._client is None:
            return False
        await self._client.set(key, json.dumps(value), ex=ttl_seconds)
        return True

    async def publish(self, channel: str, payload: dict[str, Any]) -> int:
        if self._client is None:
            return 0
        return int(await self._client.publish(channel, json.dumps(payload)))

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None