from __future__ import annotations

import time
import asyncio
from prometheus_client import Gauge, CollectorRegistry, generate_latest
from prometheus_client.core import REGISTRY
from typing import Optional

from services.queue_manager import get_queue_manager, PARTITION_COUNT


# Gauges will be created per-request and registered to a fresh CollectorRegistry to
# avoid duplicate-registration errors when this module is imported multiple times.


async def collect_metrics() -> bytes:
    qm = get_queue_manager()
    try:
        depth = await qm.get_queue_depth()
    except Exception:
        depth = 0

    # count workers by scanning heartbeat keys
    alive = 0
    try:
        from shared_state import get_redis_client
        redis = get_redis_client()
        # keys: workers:<id>
        # Note: SCAN is used to avoid blocking Redis
        cursor = b'0'
        count = 0
        async def _scan_count():
            total = 0
            cur = 0
            try:
                it = redis.scan_iter(match='workers:*')
                async for _ in it:
                    total += 1
            except Exception:
                return 0
            return total

        alive = await _scan_count()
    except Exception:
        alive = 0

    backlog_per = (depth / alive) if alive > 0 else float(depth)

    # Use a fresh registry to avoid global metric duplication when called repeatedly
    registry = CollectorRegistry()
    # Create Gauges bound to this registry
    qg = Gauge('queue_depth_total', 'Total queue depth across partitions', registry=registry)
    awg = Gauge('queue_alive_workers', 'Number of alive queue worker instances', registry=registry)
    bpg = Gauge('queue_backlog_per_worker', 'Average backlog per alive worker', registry=registry)

    qg.set(depth)
    awg.set(alive)
    bpg.set(backlog_per)

    return generate_latest(registry)
