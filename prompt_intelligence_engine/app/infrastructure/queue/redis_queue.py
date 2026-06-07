from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import redis.asyncio as redis

from prompt_intelligence_engine.app.core.config import AppConfig


class RedisJobQueue:
    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._redis: redis.Redis[str] | None = None
        self._memory_jobs: dict[str, dict[str, Any]] = {}
        self._memory_queue: list[str] = []

    async def connect(self) -> None:
        if self._redis is None:
            try:
                self._redis = redis.from_url(self._config.redis_url, decode_responses=True)
                await self._redis.ping()
            except Exception:
                self._redis = None

    async def enqueue(self, job_type: str, payload: dict[str, Any]) -> str:
        job_id = uuid4().hex
        record = {
            "job_id": job_id,
            "job_type": job_type,
            "status": "queued",
            "payload": payload,
            "result": None,
            "error": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        if self._redis is None:
            self._memory_jobs[job_id] = record
            self._memory_queue.append(job_id)
            return job_id

        await self._redis.hset(f"job:{job_id}", mapping={"payload": json.dumps(record)})
        await self._redis.lpush("prompt:intelligence:jobs", job_id)
        return job_id

    async def claim(self, timeout_seconds: int = 5) -> dict[str, Any] | None:
        if self._redis is None:
            if not self._memory_queue:
                return None
            job_id = self._memory_queue.pop(0)
            return self._memory_jobs.get(job_id)

        item = await self._redis.brpop("prompt:intelligence:jobs", timeout=timeout_seconds)
        if item is None:
            return None
        _, job_id = item
        payload = await self._redis.hget(f"job:{job_id}", "payload")
        return json.loads(payload) if payload else None

    async def complete(self, job_id: str, result: dict[str, Any]) -> None:
        if self._redis is None:
            record = self._memory_jobs.get(job_id)
            if record is not None:
                record["status"] = "completed"
                record["result"] = result
                record["updated_at"] = datetime.now(timezone.utc).isoformat()
            return

        payload = await self._redis.hget(f"job:{job_id}", "payload")
        if payload is None:
            return
        record = json.loads(payload)
        record["status"] = "completed"
        record["result"] = result
        record["updated_at"] = datetime.now(timezone.utc).isoformat()
        await self._redis.hset(f"job:{job_id}", mapping={"payload": json.dumps(record)})

    async def fail(self, job_id: str, error: str) -> None:
        if self._redis is None:
            record = self._memory_jobs.get(job_id)
            if record is not None:
                record["status"] = "failed"
                record["error"] = error
                record["updated_at"] = datetime.now(timezone.utc).isoformat()
            return

        payload = await self._redis.hget(f"job:{job_id}", "payload")
        if payload is None:
            return
        record = json.loads(payload)
        record["status"] = "failed"
        record["error"] = error
        record["updated_at"] = datetime.now(timezone.utc).isoformat()
        await self._redis.hset(f"job:{job_id}", mapping={"payload": json.dumps(record)})

    async def get(self, job_id: str) -> dict[str, Any] | None:
        if self._redis is None:
            return self._memory_jobs.get(job_id)
        payload = await self._redis.hget(f"job:{job_id}", "payload")
        return json.loads(payload) if payload else None

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None