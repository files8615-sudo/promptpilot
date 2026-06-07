from __future__ import annotations

import asyncio
import os

from services.autoscaling import AutoScaleConfig, recommend_worker_count
from services.task_queue import get_queue_depths
from shared_state import get_queue_redis_client


async def main() -> None:
    current_workers = int(os.getenv("V2_CURRENT_WORKERS", "1"))
    cfg = AutoScaleConfig(
        min_workers=int(os.getenv("V2_MIN_WORKERS", "1")),
        max_workers=int(os.getenv("V2_MAX_WORKERS", "12")),
        queue_wait_high_ms=int(os.getenv("V2_QUEUE_WAIT_HIGH_MS", "1500")),
        worker_p95_high_ms=int(os.getenv("V2_WORKER_P95_HIGH_MS", "4000")),
    )

    depths = await get_queue_depths()
    queue_depth = sum(depths.values())

    client = get_queue_redis_client()
    queue_wait_ms = 0.0
    worker_p95_ms = 0.0
    if client:
        try:
            queue_wait_ms = float((await client.get("v2:metrics:queue_wait_ms")) or 0.0)
            worker_p95_ms = float((await client.get("v2:metrics:worker_p95_ms")) or 0.0)
        except Exception:
            pass

    desired = recommend_worker_count(
        current_workers=current_workers,
        queue_depth=queue_depth,
        queue_wait_ms=queue_wait_ms,
        worker_p95_ms=worker_p95_ms,
        cfg=cfg,
    )

    if client:
        try:
            await client.set("v2:metrics:autoscale_desired_workers", str(desired), ex=120)
        except Exception:
            pass

    print(
        {
            "current_workers": current_workers,
            "desired_workers": desired,
            "queue_depth": queue_depth,
            "queue_wait_ms": queue_wait_ms,
            "worker_p95_ms": worker_p95_ms,
            "lane_depths": depths,
        }
    )


if __name__ == "__main__":
    asyncio.run(main())
