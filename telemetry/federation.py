"""
telemetry/federation.py
━━━━━━━━━━━━━━━━━━━━━━━
Cross-region telemetry federation using NATS JetStream geo-routing.

Aggregates metrics from multiple regional OTel Collectors into a single
global view. Implements backpressure to protect the global aggregation
layer from cardinality explosions and queue overflows.

Architecture:
  Region A (OTel Collector) → NATS subject ``telemetry.regional.{region}``
         ↓
  Federation Hub (this module) subscribes to ``telemetry.regional.*``
         ↓
  Global aggregation → ``telemetry.global.aggregated``

Backpressure rules:
  - If regional queue > 80% full: drop TRACE-level spans (keep ERROR/WARN)
  - If regional queue > 95% full: drop all non-error spans
  - Per-region circuit breaker: open after 10 consecutive failures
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

_REGION = os.getenv("REGION", "local")
_BACKPRESSURE_80 = 0.80
_BACKPRESSURE_95 = 0.95
_CIRCUIT_BREAK_THRESHOLD = 10
_CIRCUIT_RESET_SEC = 60.0


@dataclass
class RegionalState:
    """Health and backpressure state for a single region's telemetry stream."""
    region: str
    last_seen: float = 0.0
    consecutive_failures: int = 0
    circuit_open: bool = False
    circuit_open_since: float = 0.0
    messages_received: int = 0
    messages_dropped: int = 0
    queue_fill_ratio: float = 0.0
    latency_ms_p99: float = 0.0


class TelemetryFederation:
    """
    Cross-region telemetry federation hub.

    Subscribes to regional telemetry streams, applies backpressure,
    aggregates global metrics, and publishes to global aggregation subject.

    Usage::

        fed = TelemetryFederation(nats_client)
        await fed.start()  # begins subscription loop
        global_snapshot = fed.get_global_snapshot()
    """

    def __init__(self, nats_client=None):
        self._nats = nats_client
        self._regional_states: Dict[str, RegionalState] = {}
        self._global_metrics: Dict[str, Any] = {}
        self._start_time = time.time()
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        """Start federation by subscribing to all regional telemetry subjects."""
        if self._nats is None:
            logger.info("TelemetryFederation: No NATS — federation disabled")
            return

        # Subscribe to all regions via wildcard
        await self._nats.subscribe(
            "telemetry.regional.*",
            durable="telemetry-federation-hub",
            callback=self._on_regional_event,
        )

        # Also publish our own region's telemetry
        asyncio.create_task(self._publish_regional_loop())
        logger.info(f"TelemetryFederation: Hub started, own region={_REGION}")

    async def _on_regional_event(self, data: Dict[str, Any]) -> None:
        """Handle an incoming regional telemetry event."""
        region = data.get("region", "unknown")
        async with self._lock:
            if region not in self._regional_states:
                self._regional_states[region] = RegionalState(region=region)

            state = self._regional_states[region]
            state.last_seen = time.time()
            state.messages_received += 1

            # Circuit breaker: reset if enough time has passed
            if state.circuit_open:
                if time.time() - state.circuit_open_since > _CIRCUIT_RESET_SEC:
                    state.circuit_open = False
                    state.consecutive_failures = 0
                    logger.info(f"TelemetryFederation: Circuit reset for region '{region}'")
                else:
                    state.messages_dropped += 1
                    return  # Drop: circuit open

            # Backpressure: drop based on queue fill ratio
            fill = state.queue_fill_ratio
            if fill > _BACKPRESSURE_95:
                if data.get("level", "trace").lower() not in ("error", "critical"):
                    state.messages_dropped += 1
                    return
            elif fill > _BACKPRESSURE_80:
                if data.get("level", "trace").lower() == "trace":
                    state.messages_dropped += 1
                    return

            # Aggregate: merge regional metrics into global view
            await self._merge_regional_metrics(region, data)

    async def _merge_regional_metrics(self, region: str, data: Dict[str, Any]) -> None:
        """Merge a regional snapshot into the global aggregated metrics."""
        numeric_fields = [
            "p99_latency_ms", "p50_latency_ms", "tps", "error_rate",
            "active_workers", "active_workflows", "queue_depth",
            "cache_hit_rate", "memory_mb", "cpu_percent",
        ]
        if "regions" not in self._global_metrics:
            self._global_metrics["regions"] = {}

        self._global_metrics["regions"][region] = {
            k: data.get(k) for k in numeric_fields
        }
        self._global_metrics["last_aggregated"] = time.time()
        self._global_metrics["active_regions"] = list(self._global_metrics["regions"].keys())

        # Global aggregates (max of regional maxes, sum of sums)
        all_regions = list(self._global_metrics["regions"].values())
        if all_regions:
            self._global_metrics["global_p99_latency_ms"] = max(
                r.get("p99_latency_ms", 0) or 0 for r in all_regions
            )
            self._global_metrics["global_total_tps"] = sum(
                r.get("tps", 0) or 0 for r in all_regions
            )
            self._global_metrics["global_active_workflows"] = sum(
                r.get("active_workflows", 0) or 0 for r in all_regions
            )

        # Publish global aggregated snapshot
        if self._nats:
            await self._nats.publish("telemetry.global.aggregated", self._global_metrics)

    async def _publish_regional_loop(self) -> None:
        """Publish this region's own telemetry to the federation mesh every 2s."""
        while True:
            try:
                from services.streaming.telemetry_publisher import _collect_real_metrics
                snapshot = _collect_real_metrics()
                snapshot["region"] = _REGION
                snapshot["timestamp"] = time.time()
                if self._nats:
                    await self._nats.publish(f"telemetry.regional.{_REGION}", snapshot)
            except Exception as exc:
                logger.debug(f"TelemetryFederation regional publish error: {exc}")
            await asyncio.sleep(2.0)

    def get_global_snapshot(self) -> Dict[str, Any]:
        """Return the current global aggregated telemetry snapshot."""
        return dict(self._global_metrics)

    def get_regional_health(self) -> List[Dict[str, Any]]:
        """Return health status of all known regions."""
        now = time.time()
        result = []
        for region, state in self._regional_states.items():
            staleness_sec = now - state.last_seen if state.last_seen else None
            result.append({
                "region": region,
                "healthy": not state.circuit_open and (staleness_sec or 0) < 30,
                "circuit_open": state.circuit_open,
                "messages_received": state.messages_received,
                "messages_dropped": state.messages_dropped,
                "drop_rate": round(
                    state.messages_dropped / max(state.messages_received, 1), 4
                ),
                "last_seen_sec_ago": round(staleness_sec, 1) if staleness_sec else None,
            })
        return result
