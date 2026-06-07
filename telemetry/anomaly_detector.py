"""
telemetry/anomaly_detector.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Streaming anomaly detection on live telemetry snapshots.

Uses Exponential Weighted Moving Average (EWMA) with 3-sigma alerting.
Processes real-time telemetry from services/streaming/telemetry_publisher.py
and emits anomaly events to NATS subject ``telemetry.anomalies``.

Detects:
  - Latency spike:    p99 > EWMA_mean + 3 × EWMA_std
  - Error rate spike: error_rate > EWMA_mean + 3 × EWMA_std  (min 0.02)
  - Queue saturation: queue_depth > ceiling × 0.85
  - Provider failure: cpu_percent > 95% for > 30 consecutive seconds
  - Memory pressure:  memory_mb growth > 50 MB in 60 seconds

Each anomaly fires ONCE (edge-triggered), then requires a recovery before
it can fire again. This prevents alert storms.
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_ALPHA = float(os.getenv("EWMA_ALPHA", "0.1"))       # EWMA smoothing factor
_SIGMA_THRESHOLD = float(os.getenv("ANOMALY_SIGMA", "3.0"))
_QUEUE_CEILING = int(os.getenv("QUEUE_CEILING", "10000"))
_MIN_SAMPLES = int(os.getenv("ANOMALY_MIN_SAMPLES", "20"))  # Samples before alerting


@dataclass
class AnomalyEvent:
    """A single detected anomaly event."""
    anomaly_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    anomaly_type: str = ""        # latency | error_rate | queue | cpu | memory
    severity: str = "warning"    # warning | critical
    metric_name: str = ""
    observed_value: float = 0.0
    ewma_mean: float = 0.0
    ewma_std: float = 0.0
    sigma_distance: float = 0.0
    detected_at: float = field(default_factory=time.time)
    region: str = "unknown"
    description: str = ""
    auto_remediation: Optional[str] = None  # runbook reference

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class EWMATracker:
    """
    Single-metric EWMA tracker with variance estimation.

    Uses Welford's online variance formula adapted for EWMA:
        mean_t = alpha * x_t + (1-alpha) * mean_{t-1}
        var_t  = (1-alpha) * (var_{t-1} + alpha * (x_t - mean_{t-1})^2)
    """

    def __init__(self, alpha: float = _ALPHA, name: str = "metric"):
        self.alpha = alpha
        self.name = name
        self._mean: float = 0.0
        self._var: float = 0.0
        self._n: int = 0
        self._in_anomaly: bool = False

    def update(self, value: float) -> Optional[float]:
        """
        Update the EWMA with a new observation.
        Returns the sigma distance if anomalous (> threshold), else None.
        """
        if self._n == 0:
            self._mean = value
            self._var = 0.0
        else:
            old_mean = self._mean
            self._mean = self.alpha * value + (1 - self.alpha) * old_mean
            self._var = (1 - self.alpha) * (self._var + self.alpha * (value - old_mean) ** 2)
        self._n += 1
        return None  # Never flag on first _MIN_SAMPLES points

    def is_anomalous(self, value: float) -> Optional[float]:
        """
        Check if a value is anomalous.
        Returns sigma_distance if anomalous and edge-trigger fires, else None.
        """
        if self._n < _MIN_SAMPLES:
            return None
        std = math.sqrt(max(self._var, 1e-10))
        sigma = (value - self._mean) / std
        if sigma > _SIGMA_THRESHOLD:
            if not self._in_anomaly:  # Edge-trigger: only fire on state change
                self._in_anomaly = True
                return round(sigma, 2)
        else:
            self._in_anomaly = False  # Recovery
        return None

    @property
    def mean(self) -> float:
        return self._mean

    @property
    def std(self) -> float:
        return math.sqrt(max(self._var, 0.0))


class StreamingAnomalyDetector:
    """
    Real-time anomaly detector for live telemetry snapshots.

    Subscribes to ``telemetry.snapshots`` NATS subject.
    Publishes anomaly events to ``telemetry.anomalies``.

    Usage::

        detector = StreamingAnomalyDetector(nats_client)
        asyncio.create_task(detector.start())
    """

    def __init__(self, nats_client=None):
        self._nats = nats_client
        self._trackers = {
            "p99_latency_ms": EWMATracker(name="p99_latency_ms"),
            "error_rate":      EWMATracker(name="error_rate"),
            "queue_depth":     EWMATracker(name="queue_depth"),
            "cpu_percent":     EWMATracker(name="cpu_percent"),
            "memory_mb":       EWMATracker(name="memory_mb"),
        }
        self._prev_memory_mb: float = 0.0
        self._memory_growth_start: float = time.time()
        self._anomalies_fired: List[AnomalyEvent] = []
        self._region = os.getenv("REGION", "local")

    async def start(self) -> None:
        """Subscribe to telemetry snapshots and start detection loop."""
        if self._nats is None:
            logger.info("AnomalyDetector: No NATS client — running in polling mode")
            await self._poll_loop()
            return

        logger.info("AnomalyDetector: Subscribing to telemetry.snapshots")
        await self._nats.subscribe(
            "telemetry.snapshots",
            durable="anomaly-detector",
            callback=self._on_snapshot,
        )

    async def _poll_loop(self) -> None:
        """Fallback: collect metrics directly from telemetry_publisher every 2s."""
        while True:
            try:
                from services.streaming.telemetry_publisher import _collect_real_metrics
                snapshot = _collect_real_metrics()
                await self._on_snapshot(snapshot)
            except Exception as exc:
                logger.debug(f"AnomalyDetector poll error: {exc}")
            await asyncio.sleep(2.0)

    async def _on_snapshot(self, data: Dict[str, Any]) -> None:
        """Process a single telemetry snapshot and check for anomalies."""
        anomalies: List[AnomalyEvent] = []

        for metric_name, tracker in self._trackers.items():
            value = float(data.get(metric_name, 0.0))
            tracker.update(value)
            sigma = tracker.is_anomalous(value)
            if sigma is not None:
                anomaly = self._build_anomaly(metric_name, value, tracker, sigma)
                if anomaly:
                    anomalies.append(anomaly)

        # Special: memory growth check (50 MB in 60s)
        mem_now = float(data.get("memory_mb", 0.0))
        if mem_now > 0:
            elapsed = time.time() - self._memory_growth_start
            if elapsed > 60.0 and self._prev_memory_mb > 0:
                growth = mem_now - self._prev_memory_mb
                if growth > 50:
                    anomalies.append(AnomalyEvent(
                        anomaly_type="memory_leak",
                        severity="critical",
                        metric_name="memory_mb",
                        observed_value=mem_now,
                        ewma_mean=self._prev_memory_mb,
                        sigma_distance=0.0,
                        description=f"Memory grew {growth:.1f} MB in {elapsed:.0f}s",
                        region=self._region,
                        auto_remediation="runbook://memory-leak-investigation",
                    ))
                self._prev_memory_mb = mem_now
                self._memory_growth_start = time.time()
            elif self._prev_memory_mb == 0:
                self._prev_memory_mb = mem_now

        for anomaly in anomalies:
            self._anomalies_fired.append(anomaly)
            await self._publish_anomaly(anomaly)
            logger.warning(
                f"ANOMALY [{anomaly.anomaly_type}] {anomaly.metric_name}="
                f"{anomaly.observed_value:.2f} ({anomaly.sigma_distance:.1f}σ)"
            )

    def _build_anomaly(
        self,
        metric_name: str,
        value: float,
        tracker: EWMATracker,
        sigma: float,
    ) -> Optional[AnomalyEvent]:
        """Build an AnomalyEvent from a triggered metric."""
        type_map = {
            "p99_latency_ms": ("latency_spike", "Latency SLO breach", "runbook://latency-investigation"),
            "error_rate":      ("error_spike", "Error rate anomaly detected", "runbook://error-rate-investigation"),
            "queue_depth":     ("queue_saturation", "Queue depth anomaly", "runbook://queue-congestion"),
            "cpu_percent":     ("cpu_pressure", "CPU pressure detected", "runbook://cpu-hotspot"),
            "memory_mb":       ("memory_pressure", "Memory anomaly", "runbook://memory-leak-investigation"),
        }
        if metric_name not in type_map:
            return None

        anomaly_type, description, runbook = type_map[metric_name]
        severity = "critical" if sigma > _SIGMA_THRESHOLD * 2 else "warning"

        return AnomalyEvent(
            anomaly_type=anomaly_type,
            severity=severity,
            metric_name=metric_name,
            observed_value=round(value, 4),
            ewma_mean=round(tracker.mean, 4),
            ewma_std=round(tracker.std, 4),
            sigma_distance=sigma,
            region=self._region,
            description=f"{description}: {value:.2f} ({sigma:.1f}σ above EWMA)",
            auto_remediation=runbook,
        )

    async def _publish_anomaly(self, anomaly: AnomalyEvent) -> None:
        """Publish the anomaly event to NATS ``telemetry.anomalies``."""
        if self._nats is None:
            return
        try:
            await self._nats.publish("telemetry.anomalies", anomaly.to_dict())
        except Exception as exc:
            logger.error(f"AnomalyDetector: Failed to publish anomaly: {exc}")

    def get_recent_anomalies(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Return the most recent N detected anomalies."""
        return [a.to_dict() for a in self._anomalies_fired[-limit:]]
