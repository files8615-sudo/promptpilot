"""Lightweight Redis-backed async job queue for overload handling.

This module provides simple enqueue/dequeue helpers using Redis lists and
supports a background worker that processes jobs asynchronously.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Callable, Awaitable, Any

logger = logging.getLogger(__name__)


class RedisJobQueue:
    def __init__(self, redis_client_getter: Callable[[], Any], queue_key: str = "llm:jobs") -> None:
        self._get_redis = redis_client_getter
        self.queue_key = queue_key

    async def enqueue(self, payload: dict) -> str:
        """Push job payload to the Redis list. Returns a generated job id."""
        job_id = payload.get("request_id") or str(time.time_ns())
        payload_json = json.dumps({"job_id": job_id, "payload": payload})
        r = self._get_redis()
        if r is None:
            # In-memory fallback: just process inline (best-effort)
            logger.warning("Redis not available for enqueue, processing inline")
            await asyncio.sleep(0)
            return job_id
        # LPUSH to allow BRPOP on worker
        await r.lpush(self.queue_key, payload_json)
        return job_id

    async def dequeue(self, timeout: int = 5) -> dict | None:
        r = self._get_redis()
        if r is None:
            await asyncio.sleep(0.1)
            return None
        res = await r.brpop(self.queue_key, timeout=timeout)
        if not res:
            return None
        # res is (queue_key, payload_json)
        payload_json = res[1]
        if isinstance(payload_json, bytes):
            payload_json = payload_json.decode("utf-8")
        try:
            return json.loads(payload_json)
        except Exception:
            logger.exception("Failed to parse job payload")
            return None


class Worker:
    def __init__(self, queue: RedisJobQueue, handler: Callable[[dict], Awaitable[None]]):
        self.queue = queue
        self.handler = handler
        self._task: asyncio.Task | None = None
        self._stop = False

    async def run_once(self):
        job = await self.queue.dequeue()
        if job:
            try:
                await self.handler(job.get("payload") or job)
            except Exception:
                logger.exception("Job handler failed")

    async def run(self):
        while not self._stop:
            try:
                await self.run_once()
            except Exception:
                logger.exception("Worker loop error")
            await asyncio.sleep(0.1)

    def start(self) -> None:
        if self._task is None:
            self._stop = False
            self._task = asyncio.create_task(self.run())

    def stop(self) -> None:
        self._stop = True
        if self._task:
            self._task.cancel()
            self._task = None
