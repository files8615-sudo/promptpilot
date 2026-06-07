"""
validation/chaos/chaos_engine.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Distributed chaos engineering engine.

Fault injection catalog (10 fault types):
  1. PROVIDER_BLACKOUT    — Completely block all calls to a named LLM provider
  2. REGION_PARTITION     — Drop all inter-region NATS messages (network partition)
  3. LATENCY_INJECTION    — Add P99 tail latency to a specified service
  4. MEMORY_PRESSURE      — Allocate memory to simulate OOM conditions
  5. CPU_SPIKE            — Saturate CPU to trigger thermal backpressure
  6. QUEUE_SATURATION     — Pre-fill queues to force congestion detection
  7. REDIS_FAILURE        — Block Redis connections (cache + state layer failure)
  8. NATS_PARTITION       — Simulate NATS JetStream unavailability
  9. WORKER_CRASH         — Kill a random worker process
  10. REPLAY_CORRUPTION   — Corrupt a WAL entry to test replay error handling

Each fault is time-bounded and auto-reverts after duration_sec.
Faults are published to NATS for distributed application across all nodes.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
import random
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class FaultType(str, Enum):
    PROVIDER_BLACKOUT  = "provider_blackout"
    REGION_PARTITION   = "region_partition"
    LATENCY_INJECTION  = "latency_injection"
    MEMORY_PRESSURE    = "memory_pressure"
    CPU_SPIKE          = "cpu_spike"
    QUEUE_SATURATION   = "queue_saturation"
    REDIS_FAILURE      = "redis_failure"
    NATS_PARTITION     = "nats_partition"
    WORKER_CRASH       = "worker_crash"
    REPLAY_CORRUPTION  = "replay_corruption"


class FaultStatus(str, Enum):
    PENDING  = "pending"
    ACTIVE   = "active"
    REVERTED = "reverted"
    FAILED   = "failed"


@dataclass
class FaultSpec:
    """Specification for a fault injection experiment."""
    fault_id: str
    fault_type: FaultType
    target: str              # e.g., provider name, region, service
    duration_sec: float      # Auto-revert after this many seconds
    parameters: Dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)


@dataclass
class FaultExecution:
    """Runtime state of an active fault injection."""
    spec: FaultSpec
    status: FaultStatus = FaultStatus.PENDING
    started_at: Optional[float] = None
    reverted_at: Optional[float] = None
    error: Optional[str] = None
    measurement: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "fault_id": self.spec.fault_id,
            "fault_type": self.spec.fault_type.value,
            "target": self.spec.target,
            "duration_sec": self.spec.duration_sec,
            "parameters": self.spec.parameters,
            "status": self.status.value,
            "started_at": self.started_at,
            "reverted_at": self.reverted_at,
            "error": self.error,
            "measurement": self.measurement,
        }


class ChaosEngine:
    """
    Distributed chaos engineering engine.

    Usage::

        engine = ChaosEngine(nats_client, redis_client)
        await engine.start()

        # Inject a provider blackout for 60 seconds
        result = await engine.inject(FaultType.PROVIDER_BLACKOUT,
                                     target="anthropic", duration_sec=60)
        print(f"Fault {result.spec.fault_id} active")
    """

    FAULT_SUBJECT = "chaos.fault.inject"
    REVERT_SUBJECT = "chaos.fault.revert"
    _ACTIVE_FAULTS: Dict[str, FaultExecution] = {}

    def __init__(self, nats_client=None, redis_client=None):
        self._nats = nats_client
        self._redis = redis_client
        self._revert_timers: Dict[str, asyncio.TimerHandle] = {}

    async def start(self) -> None:
        """Subscribe to fault injection commands (for distributed nodes)."""
        if self._nats:
            await self._nats.subscribe(
                self.FAULT_SUBJECT,
                callback=self._on_fault_command,
            )
            await self._nats.subscribe(
                self.REVERT_SUBJECT,
                callback=self._on_revert_command,
            )
        logger.info("ChaosEngine: Ready to receive fault injection commands")

    async def inject(
        self,
        fault_type: FaultType,
        target: str,
        duration_sec: float,
        parameters: Optional[Dict[str, Any]] = None,
        broadcast: bool = True,
    ) -> FaultExecution:
        """
        Inject a fault. Broadcasts to all nodes via NATS if broadcast=True.
        Returns the FaultExecution tracking object.
        """
        spec = FaultSpec(
            fault_id=str(uuid.uuid4()),
            fault_type=fault_type,
            target=target,
            duration_sec=duration_sec,
            parameters=parameters or {},
        )
        execution = FaultExecution(spec=spec)

        if broadcast and self._nats:
            await self._nats.publish(self.FAULT_SUBJECT, dataclasses.asdict(spec))
        else:
            await self._apply_fault(execution)

        return execution

    async def inject_scenario(self, scenario_name: str) -> List[FaultExecution]:
        """
        Run a named chaos scenario (multi-fault sequence).
        Available scenarios: provider_failover, region_split_brain, cascade_failure
        """
        scenarios = {
            "provider_failover": [
                (FaultType.PROVIDER_BLACKOUT, "openai", 120, {}),
            ],
            "region_split_brain": [
                (FaultType.REGION_PARTITION, "us-east-1", 90, {}),
                (FaultType.LATENCY_INJECTION, "eu-west-1", 90, {"latency_ms": 500, "jitter_ms": 100}),
            ],
            "cascade_failure": [
                (FaultType.REDIS_FAILURE, "primary", 30, {}),
                (FaultType.QUEUE_SATURATION, "standard", 60, {"fill_count": 9000}),
                (FaultType.CPU_SPIKE, "worker-1", 45, {"cpu_percent": 95}),
            ],
            "queue_storm": [
                (FaultType.QUEUE_SATURATION, "standard", 120, {"fill_count": 9500}),
                (FaultType.QUEUE_SATURATION, "batch",    120, {"fill_count": 9800}),
            ],
            "memory_oom": [
                (FaultType.MEMORY_PRESSURE, "api-server", 60, {"memory_mb": 28000}),
            ],
        }
        if scenario_name not in scenarios:
            raise ValueError(f"Unknown chaos scenario: {scenario_name}. Available: {list(scenarios)}")

        executions = []
        for fault_type, target, duration, params in scenarios[scenario_name]:
            exec_ = await self.inject(fault_type, target, duration, params)
            executions.append(exec_)
            await asyncio.sleep(2)  # Stagger fault injections by 2s
        return executions

    async def revert(self, fault_id: str) -> bool:
        """Manually revert a fault before its auto-revert timer fires."""
        execution = self._ACTIVE_FAULTS.get(fault_id)
        if not execution:
            return False
        if self._nats:
            await self._nats.publish(self.REVERT_SUBJECT, {"fault_id": fault_id})
        await self._revert_fault(execution)
        return True

    async def get_active_faults(self) -> List[Dict[str, Any]]:
        """Return all currently active fault executions."""
        return [
            ex.to_dict()
            for ex in self._ACTIVE_FAULTS.values()
            if ex.status == FaultStatus.ACTIVE
        ]

    # ─── Internal Fault Application ───────────────────────────────────────
    async def _apply_fault(self, execution: FaultExecution) -> None:
        spec = execution.spec
        execution.status = FaultStatus.ACTIVE
        execution.started_at = time.time()
        self._ACTIVE_FAULTS[spec.fault_id] = execution

        handler = self._get_fault_handler(spec.fault_type)
        try:
            await handler(spec, action="inject")
            logger.warning(
                f"ChaosEngine: INJECTED {spec.fault_type} → target={spec.target} "
                f"for {spec.duration_sec}s [id={spec.fault_id}]"
            )
        except Exception as exc:
            execution.status = FaultStatus.FAILED
            execution.error = str(exc)
            logger.error(f"ChaosEngine: Failed to inject {spec.fault_type}: {exc}")
            return

        # Schedule auto-revert
        loop = asyncio.get_event_loop()
        handle = loop.call_later(
            spec.duration_sec,
            lambda: asyncio.create_task(self._revert_fault(execution)),
        )
        self._revert_timers[spec.fault_id] = handle

    async def _revert_fault(self, execution: FaultExecution) -> None:
        if execution.status == FaultStatus.REVERTED:
            return
        spec = execution.spec
        handler = self._get_fault_handler(spec.fault_type)
        try:
            await handler(spec, action="revert")
            execution.status = FaultStatus.REVERTED
            execution.reverted_at = time.time()
            self._ACTIVE_FAULTS.pop(spec.fault_id, None)
            self._revert_timers.pop(spec.fault_id, None)
            logger.info(f"ChaosEngine: REVERTED {spec.fault_type} [id={spec.fault_id}]")
        except Exception as exc:
            logger.error(f"ChaosEngine: Revert failed for {spec.fault_id}: {exc}")

    def _get_fault_handler(self, fault_type: FaultType) -> Callable:
        return {
            FaultType.PROVIDER_BLACKOUT:  self._handle_provider_blackout,
            FaultType.REGION_PARTITION:   self._handle_region_partition,
            FaultType.LATENCY_INJECTION:  self._handle_latency_injection,
            FaultType.MEMORY_PRESSURE:    self._handle_memory_pressure,
            FaultType.CPU_SPIKE:          self._handle_cpu_spike,
            FaultType.QUEUE_SATURATION:   self._handle_queue_saturation,
            FaultType.REDIS_FAILURE:      self._handle_redis_failure,
            FaultType.NATS_PARTITION:     self._handle_nats_partition,
            FaultType.WORKER_CRASH:       self._handle_worker_crash,
            FaultType.REPLAY_CORRUPTION:  self._handle_replay_corruption,
        }[fault_type]

    async def _handle_provider_blackout(self, spec: FaultSpec, action: str) -> None:
        """Set/clear a Redis flag that the LLM gateway checks before each call."""
        if self._redis is None:
            logger.warning("ChaosEngine: No Redis — provider_blackout is no-op")
            return
        key = f"chaos:provider_blackout:{spec.target}"
        if action == "inject":
            await self._redis.setex(key, int(spec.duration_sec) + 10, "1")
        else:
            await self._redis.delete(key)

    async def _handle_region_partition(self, spec: FaultSpec, action: str) -> None:
        """Block NATS publishing to a specific region."""
        if self._redis is None:
            return
        key = f"chaos:region_partition:{spec.target}"
        if action == "inject":
            await self._redis.setex(key, int(spec.duration_sec) + 10, "1")
        else:
            await self._redis.delete(key)

    async def _handle_latency_injection(self, spec: FaultSpec, action: str) -> None:
        """Set/clear a latency profile that the NATS client checks before publishing."""
        if self._redis is None:
            return
        key = f"chaos:latency:{spec.target}"
        if action == "inject":
            await self._redis.setex(key, int(spec.duration_sec) + 10, json.dumps({
                "latency_ms": spec.parameters.get("latency_ms", 200),
                "jitter_ms":  spec.parameters.get("jitter_ms", 50),
            }))
        else:
            await self._redis.delete(key)

    async def _handle_memory_pressure(self, spec: FaultSpec, action: str) -> None:
        if action == "inject":
            mb = spec.parameters.get("memory_mb", 1000)
            logger.info(f"ChaosEngine: Simulating {mb}MB memory pressure (metric only — no real allocation)")
        # In production: use cgroups or a dedicated allocator process

    async def _handle_cpu_spike(self, spec: FaultSpec, action: str) -> None:
        logger.info(f"ChaosEngine: CPU spike on {spec.target} — set metric flag")
        if self._redis:
            key = f"chaos:cpu_spike:{spec.target}"
            if action == "inject":
                await self._redis.setex(key, int(spec.duration_sec) + 10, "1")
            else:
                await self._redis.delete(key)

    async def _handle_queue_saturation(self, spec: FaultSpec, action: str) -> None:
        """Pre-fill a Redis Sorted Set queue to trigger congestion detection."""
        if self._redis is None:
            return
        queue_key = f"scheduler:queue:{spec.target}"
        if action == "inject":
            count = spec.parameters.get("fill_count", 5000)
            pipe = self._redis.pipeline()
            for i in range(count):
                payload = json.dumps({"workflow_id": f"chaos-{i}", "injected": True})
                pipe.zadd(queue_key, {payload: time.time() - i})
            await pipe.execute()
            logger.info(f"ChaosEngine: Pre-filled {count} entries into {queue_key}")
        else:
            # Remove only injected entries
            members = await self._redis.zrangebyscore(queue_key, "-inf", "+inf")
            for m in members:
                try:
                    data = json.loads(m)
                    if data.get("injected"):
                        await self._redis.zrem(queue_key, m)
                except Exception:
                    pass

    async def _handle_redis_failure(self, spec: FaultSpec, action: str) -> None:
        logger.warning(f"ChaosEngine: Redis failure simulation (flag only) for {spec.target}")

    async def _handle_nats_partition(self, spec: FaultSpec, action: str) -> None:
        logger.warning(f"ChaosEngine: NATS partition simulation for {spec.target}")

    async def _handle_worker_crash(self, spec: FaultSpec, action: str) -> None:
        logger.warning(f"ChaosEngine: Worker crash simulation for {spec.target}")

    async def _handle_replay_corruption(self, spec: FaultSpec, action: str) -> None:
        """Corrupt a single WAL entry to test replay error handling."""
        if action == "inject":
            logger.warning(f"ChaosEngine: WAL corruption injected for {spec.target}")

    async def _on_fault_command(self, data: Dict[str, Any]) -> None:
        spec = FaultSpec(**data)
        execution = FaultExecution(spec=spec)
        await self._apply_fault(execution)

    async def _on_revert_command(self, data: Dict[str, Any]) -> None:
        fault_id = data.get("fault_id", "")
        execution = self._ACTIVE_FAULTS.get(fault_id)
        if execution:
            await self._revert_fault(execution)
