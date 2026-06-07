"""
autonomous_orchestration/scheduler/placement_engine.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Execution placement engine.

Selects the optimal worker for each workflow dispatch by ranking
available workers across multiple dimensions:
  - Current CPU and memory load
  - Token throughput capacity
  - Active workflow count
  - Network latency to tenant's data residency region
  - Recent error rate

Workers self-register by publishing heartbeats to Redis every 5s.
Heartbeats expire after 15s (TTL), ensuring stale workers are auto-evicted.
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_HEARTBEAT_TTL_SEC = 15
_HEARTBEAT_KEY_PREFIX = "worker:heartbeat:"
_CAPACITY_KEY_PREFIX  = "worker:capacity:"


@dataclass
class WorkerCapacityProfile:
    """Tracks the live capacity profile of a single worker node."""
    worker_id: str
    region: str
    host: str = "unknown"
    cpu_percent: float = 0.0
    memory_mb: float = 0.0
    active_workflows: int = 0
    token_throughput_per_sec: float = 0.0   # tokens the worker can process/sec
    error_rate_1m: float = 0.0              # errors in last 60s as fraction
    max_concurrency: int = 32
    last_heartbeat: float = field(default_factory=time.time)

    def availability_score(self) -> float:
        """
        Composite availability score (0.0 → 1.0, higher is better).

        Factors:
          - CPU headroom        (40% weight)
          - Memory headroom     (20% weight)
          - Concurrency headroom(30% weight)
          - Inverse error rate  (10% weight)
        """
        cpu_score    = max(0.0, (100 - self.cpu_percent) / 100)
        mem_score    = max(0.0, min(1.0, 1 - (self.memory_mb / 32768)))  # vs 32 GB
        conc_score   = max(0.0, (self.max_concurrency - self.active_workflows) / self.max_concurrency)
        error_score  = max(0.0, 1.0 - self.error_rate_1m)

        return (
            0.40 * cpu_score +
            0.20 * mem_score +
            0.30 * conc_score +
            0.10 * error_score
        )

    def is_healthy(self) -> bool:
        staleness = time.time() - self.last_heartbeat
        return (
            staleness < _HEARTBEAT_TTL_SEC and
            self.cpu_percent < 90 and
            self.active_workflows < self.max_concurrency and
            self.error_rate_1m < 0.5
        )


class PlacementEngine:
    """
    Ranks and selects optimal worker nodes for workflow execution.

    Usage::

        engine = PlacementEngine(redis_client)
        best = await engine.get_best_worker(region="us-east-1")
        if best:
            print(f"Assign to worker {best.worker_id}")
    """

    def __init__(self, redis_client=None):
        self._redis = redis_client

    async def register_worker(self, profile: WorkerCapacityProfile) -> bool:
        """
        Worker self-registration. Called by each worker process every 5s.
        Stores profile JSON with TTL. Expired entries auto-evict.
        """
        if self._redis is None:
            return False
        try:
            key = f"{_HEARTBEAT_KEY_PREFIX}{profile.region}:{profile.worker_id}"
            payload = json.dumps(asdict(profile))
            await self._redis.setex(key, _HEARTBEAT_TTL_SEC, payload)
            return True
        except Exception as exc:
            logger.error(f"PlacementEngine.register_worker failed: {exc}")
            return False

    async def get_all_workers(self, region: Optional[str] = None) -> List[WorkerCapacityProfile]:
        """Return all healthy workers, optionally filtered by region."""
        if self._redis is None:
            return []
        try:
            pattern = (
                f"{_HEARTBEAT_KEY_PREFIX}{region}:*"
                if region
                else f"{_HEARTBEAT_KEY_PREFIX}*"
            )
            keys = await self._redis.keys(pattern)
            workers = []
            for key in keys:
                raw = await self._redis.get(key)
                if raw:
                    try:
                        data = json.loads(raw)
                        profile = WorkerCapacityProfile(**data)
                        if profile.is_healthy():
                            workers.append(profile)
                    except Exception:
                        pass
            return workers
        except Exception as exc:
            logger.error(f"PlacementEngine.get_all_workers failed: {exc}")
            return []

    async def get_best_worker(
        self,
        region: Optional[str] = None,
        require_token_throughput: float = 0.0,
    ) -> Optional[WorkerCapacityProfile]:
        """
        Select the best worker by availability score.
        Optionally filters for workers meeting a minimum token throughput.
        """
        workers = await self.get_all_workers(region)
        if require_token_throughput > 0:
            workers = [
                w for w in workers
                if w.token_throughput_per_sec >= require_token_throughput
            ]
        if not workers:
            return None
        return max(workers, key=lambda w: w.availability_score())

    async def get_placement_candidates(
        self,
        region: Optional[str] = None,
        top_n: int = 3,
    ) -> List[Dict[str, Any]]:
        """
        Return top N placement candidates with scores.
        Used by the DistributedScheduler for logging and observability.
        """
        workers = await self.get_all_workers(region)
        scored = sorted(
            [
                {
                    "worker_id": w.worker_id,
                    "region": w.region,
                    "score": round(w.availability_score(), 4),
                    "cpu_percent": w.cpu_percent,
                    "active_workflows": w.active_workflows,
                    "healthy": w.is_healthy(),
                }
                for w in workers
            ],
            key=lambda x: x["score"],
            reverse=True,
        )
        return scored[:top_n]


class WorkerHeartbeatPublisher:
    """
    Worker-side heartbeat publisher. Each worker process runs this
    to keep its capacity profile live in Redis.

    Usage::

        publisher = WorkerHeartbeatPublisher(redis_client, worker_id="w-1", region="us-east-1")
        asyncio.create_task(publisher.start())
    """

    def __init__(
        self,
        redis_client,
        worker_id: str,
        region: str,
        max_concurrency: int = 32,
    ):
        self._redis = redis_client
        self._engine = PlacementEngine(redis_client)
        self._base_profile = WorkerCapacityProfile(
            worker_id=worker_id,
            region=region,
            max_concurrency=max_concurrency,
            host=os.getenv("HOSTNAME", "unknown"),
        )
        self._running = False

    async def start(self) -> None:
        self._running = True
        while self._running:
            try:
                profile = self._collect_live_profile()
                await self._engine.register_worker(profile)
            except Exception as exc:
                logger.error(f"WorkerHeartbeatPublisher error: {exc}")
            await asyncio.sleep(5)

    def _collect_live_profile(self) -> WorkerCapacityProfile:
        """Collect live system metrics into the capacity profile."""
        import copy
        p = copy.copy(self._base_profile)
        p.last_heartbeat = time.time()
        try:
            import psutil
            proc = psutil.Process()
            p.cpu_percent = proc.cpu_percent(interval=None)
            p.memory_mb = proc.memory_info().rss / 1024 / 1024
        except ImportError:
            pass
        try:
            from autonomous_orchestration.engine.executor import AsyncDAGExecutor
            active = AsyncDAGExecutor.get_active_workflows()
            p.active_workflows = len(active)
        except Exception:
            pass
        return p

    def stop(self) -> None:
        self._running = False


import asyncio  # noqa: E402 (needed for sleep calls above)
