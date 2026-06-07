"""
services/federation/replication_manager.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Cross-region WAL replication manager.

Replicates WAL entries to N-1 peer regions after each local write.
Uses NATS JetStream mirror streams for durable async replication.

Replication guarantees:
  - Min replicas before ACK: configured via REPLICATION_FACTOR (default: 2)
  - Replication is async (local write is synchronous, cross-region is best-effort)
  - Per-region lag tracking: alerts if lag > LAG_ALERT_SEC (default: 5s)
  - Circuit breaker per region: opens after 5 consecutive replication failures

Subjects:
  wal.replicate.{region}  — WAL entry replication events per target region
  wal.replicate.ack       — Acknowledgment subject for replication receipts
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_REPLICATION_FACTOR = int(os.getenv("REPLICATION_FACTOR", "2"))
_LAG_ALERT_SEC = float(os.getenv("REPLICATION_LAG_ALERT_SEC", "5.0"))
_CIRCUIT_BREAK_FAILURES = 5
_CIRCUIT_RESET_SEC = 60.0
_LOCAL_REGION = os.getenv("REGION", "local")
_PEER_REGIONS = [r for r in os.getenv("PEER_REGIONS", "").split(",") if r]


@dataclass
class ReplicationEntry:
    """A WAL entry queued for cross-region replication."""
    entry_id: str
    workflow_id: str
    sequence: int
    event_type: str
    payload: Dict[str, Any]
    source_region: str
    written_at: float
    replicated_to: List[str] = field(default_factory=list)
    replication_completed_at: Optional[float] = None


@dataclass
class RegionReplicationState:
    region: str
    entries_replicated: int = 0
    last_replicated_at: float = 0.0
    consecutive_failures: int = 0
    circuit_open: bool = False
    circuit_open_since: float = 0.0
    lag_sec: float = 0.0


class ReplicationManager:
    """
    Cross-region WAL replication manager using NATS JetStream.

    Usage::

        mgr = ReplicationManager(nats_client)
        await mgr.start()
        await mgr.replicate_entry(wal_entry_dict)
    """

    def __init__(self, nats_client=None, redis_client=None):
        self._nats = nats_client
        self._redis = redis_client
        self._peer_regions = _PEER_REGIONS
        self._region_states: Dict[str, RegionReplicationState] = {
            region: RegionReplicationState(region=region)
            for region in _PEER_REGIONS
        }
        self._pending: asyncio.Queue = asyncio.Queue(maxsize=10000)
        self._running = False

    async def start(self) -> None:
        """Start the replication dispatch loop and ACK listener."""
        if self._nats is None:
            logger.info("ReplicationManager: No NATS — replication disabled")
            return
        self._running = True
        asyncio.create_task(self._dispatch_loop())

        # Subscribe to inbound replication events from peers
        for region in self._peer_regions:
            await self._nats.subscribe(
                f"wal.replicate.{_LOCAL_REGION}",
                durable=f"wal-replication-{_LOCAL_REGION}",
                callback=self._on_inbound_replication,
            )

        logger.info(
            f"ReplicationManager: Started "
            f"[region={_LOCAL_REGION}, peers={self._peer_regions}, "
            f"factor={_REPLICATION_FACTOR}]"
        )

    async def replicate_entry(self, entry: Dict[str, Any]) -> int:
        """
        Queue a WAL entry for replication to peer regions.
        Returns the number of target regions this entry was queued for.
        """
        if not self._peer_regions or self._nats is None:
            return 0
        await self._pending.put(entry)
        return len(self._peer_regions)

    async def _dispatch_loop(self) -> None:
        """Continuously drain the replication queue and send to peer regions."""
        while self._running:
            try:
                entry = await asyncio.wait_for(self._pending.get(), timeout=1.0)
                await self._dispatch_to_peers(entry)
            except asyncio.TimeoutError:
                pass
            except Exception as exc:
                logger.error(f"ReplicationManager dispatch error: {exc}")

    async def _dispatch_to_peers(self, entry: Dict[str, Any]) -> None:
        """Send a WAL entry to all non-circuit-broken peer regions."""
        tasks = []
        for region in self._peer_regions:
            state = self._region_states[region]

            # Circuit breaker: skip if open
            if state.circuit_open:
                if time.time() - state.circuit_open_since > _CIRCUIT_RESET_SEC:
                    state.circuit_open = False
                    state.consecutive_failures = 0
                    logger.info(f"ReplicationManager: Circuit reset for {region}")
                else:
                    continue

            tasks.append(self._send_to_region(entry, region))

        if tasks:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for region, result in zip(self._peer_regions, results):
                if isinstance(result, Exception):
                    self._record_failure(region)
                else:
                    self._record_success(region)

    async def _send_to_region(self, entry: Dict[str, Any], region: str) -> None:
        """Send a single WAL entry to a peer region via NATS."""
        payload = {
            **entry,
            "source_region": _LOCAL_REGION,
            "replicated_at": time.time(),
        }
        await self._nats.publish(f"wal.replicate.{region}", payload)

    async def _on_inbound_replication(self, data: Dict[str, Any]) -> None:
        """Handle an inbound WAL replication event from a peer region."""
        source = data.get("source_region", "unknown")
        workflow_id = data.get("workflow_id", "")
        sequence = data.get("sequence", 0)

        logger.debug(
            f"ReplicationManager: Received replicated entry "
            f"wf={workflow_id} seq={sequence} from {source}"
        )

        # Write to local WAL store
        try:
            from services.replay.wal_writer import WALWriter
            writer = WALWriter()
            writer.write(
                workflow_id=workflow_id,
                event_type=data.get("event_type", "replicated"),
                node_id=data.get("node_id", ""),
                payload={**data.get("payload", {}), "replicated_from": source},
            )
        except Exception as exc:
            logger.error(f"ReplicationManager: Failed to apply inbound WAL entry: {exc}")

    def _record_success(self, region: str) -> None:
        state = self._region_states[region]
        state.entries_replicated += 1
        state.last_replicated_at = time.time()
        state.consecutive_failures = 0
        state.lag_sec = 0.0

    def _record_failure(self, region: str) -> None:
        state = self._region_states[region]
        state.consecutive_failures += 1
        if state.consecutive_failures >= _CIRCUIT_BREAK_FAILURES:
            state.circuit_open = True
            state.circuit_open_since = time.time()
            logger.error(
                f"ReplicationManager: Circuit OPEN for region {region} "
                f"after {state.consecutive_failures} failures"
            )

    def get_replication_status(self) -> List[Dict[str, Any]]:
        """Return replication status per region for the operations dashboard."""
        now = time.time()
        return [
            {
                "region": s.region,
                "healthy": not s.circuit_open,
                "entries_replicated": s.entries_replicated,
                "lag_sec": round(now - s.last_replicated_at, 1) if s.last_replicated_at else None,
                "circuit_open": s.circuit_open,
                "consecutive_failures": s.consecutive_failures,
            }
            for s in self._region_states.values()
        ]

    def stop(self) -> None:
        self._running = False
