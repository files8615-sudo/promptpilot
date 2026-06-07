from __future__ import annotations

import asyncio
from typing import Any

from prompt_intelligence_engine.app.domain.models import PipelineMode, PromptRequest, ProviderName


class QueueWorker:
    def __init__(self, queue, orchestrator, logger) -> None:
        self._queue = queue
        self._orchestrator = orchestrator
        self._logger = logger
        self._running = False

    async def run(self) -> None:
        self._running = True
        while self._running:
            job = await self._queue.claim(timeout_seconds=3)
            if job is None:
                await asyncio.sleep(0.2)
                continue

            job_id = job["job_id"]
            try:
                request = PromptRequest.model_validate(job["payload"])
                result = await self._orchestrator.run(request)
                await self._queue.complete(job_id, result.model_dump())
            except Exception as exc:  # deliberate: failed jobs must never stop the worker loop
                self._logger.exception("job_failed", job_id=job_id)
                await self._queue.fail(job_id, str(exc))

    async def stop(self) -> None:
        self._running = False