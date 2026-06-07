"""
services/federation/cluster_registry.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Global cluster registry for the active-active federation fabric.

Maintains a live map of all known clusters. Each cluster self-registers
by publishing a heartbeat to Redis every 5s. Entries expire after 15s.

Exposes:
  get_all_clusters()           — all known clusters with health status
  get_nearest_healthy_cluster() — best cluster for a given origin region
  get_cluster(cluster_id)      — specific cluster details

Cluster health is computed from:
  - Heartbeat freshness (< 15s)
  - CPU < 90%
  - Memory < 85%
  - Active workflows < max_capacity
  - Error rate < 10%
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
_CLUSTER_KEY_PREFIX = "cluster:registry:"
_REGION_LATENCY_KEY_PREFIX = "cluster:latency:"


@dataclass
class ClusterProfile:
    """Live profile of a single cluster in the federation."""
    cluster_id: str
    region: str
    api_endpoint: str
    cpu_percent: float = 0.0
    memory_percent: float = 0.0
    active_workflows: int = 0
    max_capacity: int = 500
    error_rate_1m: float = 0.0
    inter_region_latency_ms: Dict[str, float] = field(default_factory=dict)
    last_heartbeat: float = field(default_factory=time.time)
    version: str = "unknown"

    @property
    def is_healthy(self) -> bool:
        staleness = time.time() - self.last_heartbeat
        return (
            staleness < _HEARTBEAT_TTL_SEC and
            self.cpu_percent < 90.0 and
            self.memory_percent < 85.0 and
            self.active_workflows < self.max_capacity and
            self.error_rate_1m < 0.10
        )

    def health_score(self) -> float:
        """Composite health score 0.0–1.0 (higher = healthier)."""
        if not self.is_healthy:
            return 0.0
        return (
            0.35 * (1 - self.cpu_percent / 100) +
            0.25 * (1 - self.memory_percent / 100) +
            0.30 * (1 - self.active_workflows / max(self.max_capacity, 1)) +
            0.10 * (1 - self.error_rate_1m)
        )

    def latency_to(self, target_region: str) -> float:
        """Inter-region latency (ms) to target_region, or 999 if unknown."""
        return self.inter_region_latency_ms.get(target_region, 999.0)


class ClusterRegistry:
    """
    Global cluster registry with health-aware selection.

    Usage::

        registry = ClusterRegistry(redis_client)
        await registry.register_self(my_cluster_profile)
        best = await registry.get_nearest_healthy_cluster("us-east-1")
    """

    def __init__(self, redis_client=None):
        self._redis = redis_client
        self._local_cluster_id = os.getenv("CLUSTER_ID", "local")
        self._running = False

    async def register_self(self, profile: ClusterProfile) -> bool:
        """Register this cluster's profile with the registry."""
        if self._redis is None:
            return False
        try:
            key = f"{_CLUSTER_KEY_PREFIX}{profile.cluster_id}"
            profile.last_heartbeat = time.time()
            await self._redis.setex(
                key, _HEARTBEAT_TTL_SEC, json.dumps(asdict(profile))
            )
            return True
        except Exception as exc:
            logger.error(f"ClusterRegistry.register_self failed: {exc}")
            return False

    async def get_all_clusters(self) -> List[ClusterProfile]:
        """Return all known clusters (healthy or not)."""
        if self._redis is None:
            return []
        try:
            keys = await self._redis.keys(f"{_CLUSTER_KEY_PREFIX}*")
            profiles = []
            for key in keys:
                raw = await self._redis.get(key)
                if raw:
                    try:
                        data = json.loads(raw)
                        profiles.append(ClusterProfile(**data))
                    except Exception:
                        pass
            return profiles
        except Exception as exc:
            logger.error(f"ClusterRegistry.get_all_clusters failed: {exc}")
            return []

    async def get_healthy_clusters(self) -> List[ClusterProfile]:
        """Return only healthy clusters."""
        return [c for c in await self.get_all_clusters() if c.is_healthy]

    async def get_cluster(self, cluster_id: str) -> Optional[ClusterProfile]:
        """Look up a specific cluster by ID."""
        if self._redis is None:
            return None
        try:
            raw = await self._redis.get(f"{_CLUSTER_KEY_PREFIX}{cluster_id}")
            if not raw:
                return None
            return ClusterProfile(**json.loads(raw))
        except Exception as exc:
            logger.error(f"ClusterRegistry.get_cluster failed: {exc}")
            return None

    async def get_nearest_healthy_cluster(
        self, origin_region: str, exclude_cluster_ids: Optional[List[str]] = None
    ) -> Optional[ClusterProfile]:
        """
        Find the best healthy cluster for executing a workflow from origin_region.
        Ranks by: latency to origin_region → health score.
        """
        exclude = set(exclude_cluster_ids or [])
        clusters = [
            c for c in await self.get_healthy_clusters()
            if c.cluster_id not in exclude
        ]
        if not clusters:
            return None

        # Sort: prefer same region → then by latency → then by health score
        def rank(c: ClusterProfile) -> tuple:
            same_region = c.region == origin_region
            latency = c.latency_to(origin_region)
            return (
                0 if same_region else 1,   # Same-region first
                latency,                    # Lower latency preferred
                -c.health_score(),          # Higher health score preferred
            )

        return min(clusters, key=rank)

    async def get_cluster_health_map(self) -> Dict[str, Any]:
        """Return a map of cluster_id → health summary for the operations dashboard."""
        clusters = await self.get_all_clusters()
        return {
            c.cluster_id: {
                "region": c.region,
                "healthy": c.is_healthy,
                "health_score": round(c.health_score(), 4),
                "cpu_percent": c.cpu_percent,
                "active_workflows": c.active_workflows,
                "error_rate_1m": c.error_rate_1m,
                "last_seen_sec_ago": round(time.time() - c.last_heartbeat, 1),
            }
            for c in clusters
        }

    async def start_heartbeat(self, profile: ClusterProfile) -> None:
        """Start the self-registration heartbeat loop."""
        import asyncio
        self._running = True
        while self._running:
            try:
                await self.register_self(profile)
            except Exception as exc:
                logger.error(f"ClusterRegistry heartbeat error: {exc}")
            await asyncio.sleep(5)

    def stop(self) -> None:
        self._running = False
