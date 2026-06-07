from __future__ import annotations

import asyncio

from prompt_intelligence_engine.app.bootstrap import build_container
from prompt_intelligence_engine.app.core.config import get_config
from prompt_intelligence_engine.app.core.logging import configure_logging, get_logger
from prompt_intelligence_engine.app.infrastructure.queue.worker import QueueWorker


async def main() -> None:
    config = get_config()
    configure_logging(config.log_level)
    logger = get_logger("prompt-intelligence-worker")
    container = await build_container(config)
    worker = QueueWorker(container.queue, container.orchestrator, logger)
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())