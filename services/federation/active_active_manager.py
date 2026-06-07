"""
services/federation/active_active_manager.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Active-active execution fabric manager with vector clock CRDT.

Responsibilities:
  1. Route new workflow execution requests to the optimal cluster
  2. Handle mid-execution migration: serialize → transfer checkpoint → resume
  3. Detect concurrent state updates via vector clocks
  4. Merge concurrent updates using CRDT-like semantics (last-write-wins with
     vector clock ordering for deterministic conflict resolution)

Vector Clock:
  Each workflow state update carries a vector clock {region: counter}.
  When two regions concurrently update the same workflow, the clocks are
  compared to determine causal order:
    - If A.clock dominates B.clock → A happened-after B (A wins)
    - If clocks are concurrent (neither dominates) → merge with CRDT merge
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_LOCAL_REGION = os.getenv("REGION", "local")
_MIGRATION_TIMEOUT_SEC = float(os.getenv("MIGRATION_TIMEOUT_SEC", "30.0"))


VectorClock = Dict[str, int]  # region → logical clock


def clock_dominates(a: VectorClock, b: VectorClock) -> bool:
    """Returns True if clock A happened-after clock B (A ≥ B on all, A > B on at least one)."""
    regions = set(a) | set(b)
    at_least_one_greater = False
    for r in regions:
        av = a.get(r, 0)
        bv = b.get(r, 0)
        if av < bv:
            return False
        if av > bv:
            at_least_one_greater = True
    return at_least_one_greater


def clock_concurrent(a: VectorClock, b: VectorClock) -> bool:
    """Returns True if A and B are concurrent (neither dominates the other)."""
    return not clock_dominates(a, b) and not clock_dominates(b, a) and a != b


def merge_clocks(a: VectorClock, b: VectorClock) -> VectorClock:
    """Merge two vector clocks by taking the max of each region's counter."""
    regions = set(a) | set(b)
    return {r: max(a.get(r, 0), b.get(r, 0)) for r in regions}


@dataclass
class WorkflowState:
    """Distributed workflow state with vector clock for CRDT merge."""
    workflow_id: str
    status: str           # running | paused | completed | failed | migrating
    completed_nodes: List[str] = field(default_factory=list)
    context: Dict[str, Any] = field(default_factory=dict)
    vector_clock: VectorClock = field(default_factory=dict)
    owner_cluster: str = ""
    owner_region: str = ""
    last_updated: float = field(default_factory=time.time)


class ActiveActiveManager:
    """
    Active-active federation execution manager.

    Usage::

        mgr = ActiveActiveManager(redis_client, nats_client, cluster_registry)
        result = await mgr.route_workflow(workflow_id, context, tenant_region)
        await mgr.migrate_workflow(workflow_id, from_cluster, to_cluster)
    """

    WORKFLOW_STATE_KEY = "federation:workflow:{workflow_id}"
    MIGRATION_LOCK_KEY = "federation:migration:lock:{workflow_id}"

    def __init__(self, redis_client=None, nats_client=None, cluster_registry=None):
        self._redis = redis_client
        self._nats = nats_client
        self._registry = cluster_registry
        self._local_clock: VectorClock = {_LOCAL_REGION: 0}

    async def route_workflow(
        self,
        workflow_id: str,
        context: Dict[str, Any],
        preferred_region: Optional[str] = None,
    ) -> Optional[str]:
        """
        Route a new workflow to the optimal cluster.
        Returns the cluster_id that will execute the workflow, or None if no cluster available.
        """
        if self._registry is None:
            return None

        target_cluster = await self._registry.get_nearest_healthy_cluster(
            origin_region=preferred_region or _LOCAL_REGION
        )
        if not target_cluster:
            logger.warning(f"ActiveActiveManager: No healthy cluster for workflow {workflow_id}")
            return None

        # Initialize workflow state with vector clock
        state = WorkflowState(
            workflow_id=workflow_id,
            status="running",
            context=context,
            vector_clock={_LOCAL_REGION: 1},
            owner_cluster=target_cluster.cluster_id,
            owner_region=target_cluster.region,
        )
        await self._save_state(state)

        # Dispatch to target cluster via NATS
        if self._nats and target_cluster.cluster_id:
            await self._nats.publish(
                f"scheduler.dispatch.{target_cluster.region}", {
                    "workflow_id": workflow_id,
                    "context": context,
                    "assigned_cluster": target_cluster.cluster_id,
                    "routed_from": _LOCAL_REGION,
                }
            )
        logger.info(
            f"ActiveActiveManager: Routed {workflow_id} → "
            f"cluster={target_cluster.cluster_id} region={target_cluster.region}"
        )
        return target_cluster.cluster_id

    async def migrate_workflow(
        self, workflow_id: str, from_cluster_id: str, to_cluster_id: str
    ) -> bool:
        """
        Migrate an in-flight workflow from one cluster to another.
        Serializes checkpoint, transfers, resumes on target.
        """
        # Acquire migration lock (prevent concurrent migrations of same workflow)
        lock_key = self.MIGRATION_LOCK_KEY.format(workflow_id=workflow_id)
        if self._redis:
            acquired = await self._redis.set(
                lock_key, f"{from_cluster_id}→{to_cluster_id}",
                nx=True, ex=int(_MIGRATION_TIMEOUT_SEC + 10)
            )
            if not acquired:
                logger.warning(
                    f"ActiveActiveManager: Migration lock held for {workflow_id} — aborting"
                )
                return False

        try:
            # Load current state
            state = await self._load_state(workflow_id)
            if not state:
                return False

            # Mark as migrating
            state.status = "migrating"
            self._tick_clock(state)
            await self._save_state(state)

            # Serialize checkpoint
            checkpoint = await self._serialize_checkpoint(workflow_id, state)

            # Notify target cluster
            if self._nats:
                await self._nats.publish(f"migration.receive.{to_cluster_id}", {
                    "workflow_id": workflow_id,
                    "from_cluster": from_cluster_id,
                    "checkpoint": checkpoint,
                    "vector_clock": state.vector_clock,
                })

            # Update state: new owner
            state.status = "running"
            state.owner_cluster = to_cluster_id
            self._tick_clock(state)
            await self._save_state(state)

            logger.info(
                f"ActiveActiveManager: Migrated {workflow_id} "
                f"{from_cluster_id} → {to_cluster_id}"
            )
            return True

        finally:
            if self._redis:
                await self._redis.delete(lock_key)

    async def merge_concurrent_update(
        self, workflow_id: str, remote_state: WorkflowState
    ) -> WorkflowState:
        """
        Apply a concurrent state update using CRDT merge.
        If local and remote are concurrent: merge clocks and union completed_nodes.
        """
        local_state = await self._load_state(workflow_id)
        if not local_state:
            await self._save_state(remote_state)
            return remote_state

        local_clock = local_state.vector_clock
        remote_clock = remote_state.vector_clock

        if clock_dominates(remote_clock, local_clock):
            # Remote is strictly newer → accept remote
            await self._save_state(remote_state)
            return remote_state
        elif clock_dominates(local_clock, remote_clock):
            # Local is strictly newer → keep local
            return local_state
        else:
            # Concurrent → CRDT merge
            merged = WorkflowState(
                workflow_id=workflow_id,
                status=remote_state.status if remote_state.last_updated > local_state.last_updated else local_state.status,
                completed_nodes=list(set(local_state.completed_nodes) | set(remote_state.completed_nodes)),
                context={**local_state.context, **remote_state.context},
                vector_clock=merge_clocks(local_clock, remote_clock),
                owner_cluster=local_state.owner_cluster,
                owner_region=local_state.owner_region,
                last_updated=time.time(),
            )
            await self._save_state(merged)
            logger.info(f"ActiveActiveManager: CRDT merged state for {workflow_id}")
            return merged

    def _tick_clock(self, state: WorkflowState) -> None:
        """Increment the local region's counter in the workflow's vector clock."""
        state.vector_clock[_LOCAL_REGION] = state.vector_clock.get(_LOCAL_REGION, 0) + 1
        state.last_updated = time.time()

    async def _save_state(self, state: WorkflowState) -> None:
        if self._redis is None:
            return
        key = self.WORKFLOW_STATE_KEY.format(workflow_id=state.workflow_id)
        await self._redis.setex(key, 86400, json.dumps({
            "workflow_id": state.workflow_id,
            "status": state.status,
            "completed_nodes": state.completed_nodes,
            "vector_clock": state.vector_clock,
            "owner_cluster": state.owner_cluster,
            "owner_region": state.owner_region,
            "last_updated": state.last_updated,
        }))

    async def _load_state(self, workflow_id: str) -> Optional[WorkflowState]:
        if self._redis is None:
            return None
        try:
            key = self.WORKFLOW_STATE_KEY.format(workflow_id=workflow_id)
            raw = await self._redis.get(key)
            if not raw:
                return None
            d = json.loads(raw)
            return WorkflowState(**d)
        except Exception as exc:
            logger.error(f"ActiveActiveManager._load_state failed: {exc}")
            return None

    async def _serialize_checkpoint(
        self, workflow_id: str, state: WorkflowState
    ) -> Dict[str, Any]:
        """Serialize the workflow checkpoint for migration transfer."""
        try:
            from services.replay.wal_reader import WALReader
            reader = WALReader()
            events = list(reader.replay_workflow(workflow_id))
            last_committed_state = reader.get_last_committed_state(workflow_id) if hasattr(reader, 'get_last_committed_state') else {}
        except Exception:
            events = []
            last_committed_state = {}

        return {
            "workflow_id": workflow_id,
            "status": state.status,
            "completed_nodes": state.completed_nodes,
            "vector_clock": state.vector_clock,
            "context": state.context,
            "wal_event_count": len(events),
            "last_committed_state": last_committed_state,
            "serialized_at": time.time(),
        }
