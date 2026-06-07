from __future__ import annotations

import asyncio
import os
import time
import logging
from prometheus_client import Gauge, start_http_server

logger = logging.getLogger(__name__)

QUEUE_DEPTH = Gauge('queue_depth_total', 'Total queue depth across partitions')
ALIVE_WORKERS = Gauge('queue_alive_workers', 'Number of alive queue worker instances')
BACKLOG_PER_WORKER = Gauge('queue_backlog_per_worker', 'Average backlog per alive worker')

POLL_INTERVAL = float(os.getenv('METRICS_SIDECAR_POLL_INTERVAL', '5.0'))
HTTP_PORT = int(os.getenv('METRICS_SIDECAR_PORT', '9101'))


async def _count_alive_workers(redis) -> int:
    try:
        # async scan_iter available on redis-py asyncio client
        total = 0
        async for _ in redis.scan_iter(match='workers:*'):
            total += 1
        return total
    except Exception:
        return 0


async def poll_loop():
    from services.queue_manager import get_queue_manager
    from shared_state import get_redis_client

    qm = get_queue_manager()
    redis = None
    try:
        redis = get_redis_client()
    except Exception:
        redis = None

    while True:
        try:
            depth = await qm.get_queue_depth()
        except Exception:
            depth = 0

        alive = 0
        if redis:
            try:
                alive = await _count_alive_workers(redis)
            except Exception:
                alive = 0

        backlog = (depth / alive) if alive > 0 else float(depth)

        QUEUE_DEPTH.set(depth)
        ALIVE_WORKERS.set(alive)
        BACKLOG_PER_WORKER.set(backlog)

        await asyncio.sleep(POLL_INTERVAL)


def run_sidecar():
    # start prometheus HTTP server in background thread
    start_http_server(HTTP_PORT)
    logger.info("metrics sidecar: HTTP server started on port %d", HTTP_PORT)
    # run async poll loop
    asyncio.run(poll_loop())


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    run_sidecar()
