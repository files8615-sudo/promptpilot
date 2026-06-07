from __future__ import annotations

import json
import os
import hashlib
from typing import Any, Literal

from services.queue_client import get_queue_client
from shared_state import get_queue_redis_client, redis_call

QueueName = Literal["fast", "heavy", "optimization"]

QUEUE_PARTITIONS = max(1, int(os.getenv("V2_QUEUE_PARTITIONS", "4")))


def _lane_queue_keys(queue_name: QueueName) -> list[str]:
    return [f"v2:queue:{queue_name}:q:{idx}" for idx in range(QUEUE_PARTITIONS)]


QUEUE_KEYS: dict[QueueName, list[str]] = {
    "fast": _lane_queue_keys("fast"),
    "heavy": _lane_queue_keys("heavy"),
    "optimization": _lane_queue_keys("optimization"),
}

QUEUE_MAX_DEPTH = int(os.getenv("V2_QUEUE_MAX_DEPTH", "500"))
QUEUE_SOFT_DEPTH = int(os.getenv("V2_QUEUE_SOFT_DEPTH", "350"))
WORKER_P95_HIGH_MS = int(os.getenv("V2_WORKER_P95_HIGH_MS", "4000"))
QUEUE_WAIT_HIGH_MS = int(os.getenv("V2_QUEUE_WAIT_HIGH_MS", "1500"))


class QueueOverloadedError(RuntimeError):
    pass


def _stable_partition(value: str) -> int:
    digest = hashlib.sha256((value or "fallback").encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % QUEUE_PARTITIONS


def choose_queue(priority: str, enable_optimization: bool) -> QueueName:
    if enable_optimization:
        return "optimization"
    if priority == "high":
        return "fast"
    return "heavy"


def select_partitioned_queue(queue_name: QueueName, shard_key: str = "") -> str:
    """Return the concrete Redis key for the partition that shard_key maps to."""
    keys = QUEUE_KEYS[queue_name]
    partition = _stable_partition(shard_key)
    return keys[partition]



async def enqueue_job(queue_name: QueueName, job_payload: dict, shard_key: str = "") -> None:
    queue_client = get_queue_client()
    keys = QUEUE_KEYS[queue_name]
    partition = _stable_partition(shard_key)
    selected_key = keys[partition]

    client = get_queue_redis_client()
    if not client:
        raise RuntimeError("Redis is not available for enqueue")

    depth = int(
        await redis_call(
            "queue",
            lambda: client.llen(selected_key),
            timeout_seconds=0.35,
            fallback=0,
        )
        or 0
    )
    if depth >= QUEUE_MAX_DEPTH:
        raise QueueOverloadedError(f"queue depth exceeded hard limit: {depth}")

    pushed = await queue_client.push(selected_key, json.dumps(job_payload))
    if pushed is None:
        raise RuntimeError("queue push failed")


async def get_queue_depths() -> dict[str, int]:
    client = get_queue_redis_client()
    if not client:
        return {lane: 0 for lane in QUEUE_KEYS.keys()}
    depths: dict[str, int] = {}
    for lane, keys in QUEUE_KEYS.items():
        lane_depth = 0
        for queue_key in keys:
            lane_depth += int(
                await redis_call("queue", lambda qk=queue_key: client.llen(qk), timeout_seconds=0.35, fallback=0) or 0
            )
        depths[lane] = lane_depth
    return depths


async def get_admission_state() -> dict[str, Any]:
    """Admission signal based on queue depth and observed worker p95 latency."""
    client = get_queue_redis_client()
    if not client:
        return {"state": "degraded", "reason": "queue_redis_unavailable", "load_tier": "degraded"}

    depths = await get_queue_depths()
    total_depth = sum(depths.values())
    p95_raw = await redis_call("queue", lambda: client.get("v2:metrics:worker_p95_ms"), timeout_seconds=0.35, fallback="0")
    wait_raw = await redis_call("queue", lambda: client.get("v2:metrics:queue_wait_ms"), timeout_seconds=0.35, fallback="0")
    p95_ms = int(float(p95_raw or 0))
    queue_wait_ms = int(float(wait_raw or 0))

    overloaded = (
        total_depth >= QUEUE_MAX_DEPTH
        or p95_ms >= (WORKER_P95_HIGH_MS * 2)
        or queue_wait_ms >= (QUEUE_WAIT_HIGH_MS * 2)
    )
    degraded = (
        total_depth >= QUEUE_SOFT_DEPTH
        or p95_ms >= WORKER_P95_HIGH_MS
        or queue_wait_ms >= QUEUE_WAIT_HIGH_MS
    )

    load_tier = "overloaded" if overloaded else ("degraded" if degraded else "normal")

    if total_depth >= QUEUE_MAX_DEPTH:
        return {
            "state": "reject",
            "http_status": 429,
            "reason": "queue_overloaded",
            "depth": total_depth,
            "p95_ms": p95_ms,
            "queue_wait_ms": queue_wait_ms,
            "load_tier": load_tier,
        }

    if overloaded:
        return {
            "state": "degraded",
            "reason": "system_overloaded",
            "depth": total_depth,
            "p95_ms": p95_ms,
            "queue_wait_ms": queue_wait_ms,
            "load_tier": load_tier,
        }

    if degraded:
        return {
            "state": "degraded",
            "reason": "high_pressure",
            "depth": total_depth,
            "p95_ms": p95_ms,
            "queue_wait_ms": queue_wait_ms,
            "load_tier": load_tier,
        }

    return {
        "state": "normal",
        "reason": "ok",
        "depth": total_depth,
        "p95_ms": p95_ms,
        "queue_wait_ms": queue_wait_ms,
        "load_tier": load_tier,
    }

import asyncio
import logging

logger = logging.getLogger(__name__)

async def background_fuzzing_loop():
    from services.adversarial_engine import adversarial_engine
    from services.output_safety import get_output_safety_filter
    while True:
        try:
            safety_svc = get_output_safety_filter()
            await adversarial_engine.run_fuzzing_loop(safety_svc)
        except Exception as e:
            logger.debug('Fuzzing loop error (non-critical): %s', e)
        await asyncio.sleep(3600)  # run every hour

async def background_shadow_execution_loop():
    from services.drift_monitor import drift_monitor
    from services.golden_dataset import get_golden_guard
    from services.provider_router import provider_router
    _delay = 1800  # start at 30 min, back off to 2h if providers are down
    while True:
        try:
            guard = get_golden_guard()
            prompts = guard.get_prompts()
            await drift_monitor.shadow_execution(prompts, provider_router)
            _delay = 1800  # reset to normal on success
        except Exception as e:
            _delay = min(_delay * 2, 7200)  # back off up to 2h
            logger.debug('Shadow execution loop error (retrying in %ds): %s', _delay, e)
        await asyncio.sleep(_delay)

async def background_shadow_execution_loop():
    from services.drift_monitor import drift_monitor
    from services.golden_dataset import get_golden_guard
    from services.provider_router import provider_router
    _delay = 1800  # start at 30 min, back off to 2h if providers are down
    while True:
        try:
            guard = get_golden_guard()
            prompts = guard.get_prompts()
            await drift_monitor.shadow_execution(prompts, provider_router)
            _delay = 1800  # reset to normal on success
        except Exception as e:
            _delay = min(_delay * 2, 7200)  # back off up to 2h
            logger.debug('Shadow execution loop error (retrying in %ds): %s', _delay, e)
        await asyncio.sleep(_delay)

async def background_gc_families_loop():
    from services.secure_token_store import SecureTokenStore
    store = SecureTokenStore()
    while True:
        try:
            pruned = await store.gc_expired_families()
            if pruned > 0:
                logger.info('GC pruned %d expired token families', pruned)
        except Exception as e:
            logger.debug('GC token families loop error (non-critical, Redis may be offline): %s', e)
        await asyncio.sleep(86400)  # run every 24 hours

def start_background_loops():
    asyncio.create_task(background_fuzzing_loop())
    asyncio.create_task(background_shadow_execution_loop())
    asyncio.create_task(background_gc_families_loop())
