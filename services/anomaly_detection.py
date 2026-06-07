from __future__ import annotations

import asyncio
import logging
import math
import os
import statistics
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional

from observability.metrics import ai_anomaly_events_total, ai_anomaly_score

logger = logging.getLogger(__name__)

ANOMALY_POLL_SECONDS = float(os.getenv("ANOMALY_POLL_SECONDS", "30"))
ANOMALY_WINDOW_SIZE = int(os.getenv("ANOMALY_WINDOW_SIZE", "40"))
ANOMALY_MIN_SAMPLES = int(os.getenv("ANOMALY_MIN_SAMPLES", "8"))
ANOMALY_Z_THRESHOLD = float(os.getenv("ANOMALY_Z_THRESHOLD", "3.0"))
ANOMALY_STREAM_KEY = os.getenv("ANOMALY_STREAM_KEY", "stream:ai_anomalies")

MetricSnapshot = Dict[str, float]
SampleFn = Callable[[], Awaitable[MetricSnapshot]]


@dataclass
class AnomalyFinding:
    metric: str
    score: float
    current: float
    mean: float
    stddev: float
    severity: str
    timestamp: float


class AnomalyDetector:
    """Small-footprint statistical anomaly detector for AI runtime signals."""

    def __init__(self) -> None:
        self._history: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=ANOMALY_WINDOW_SIZE))
        self._last_score: float = 0.0
        self._shutdown = False
        self._task: Optional[asyncio.Task] = None

    def start_loop(self, sample_fn: SampleFn) -> None:
        if self._task is None or self._task.done():
            self._shutdown = False
            self._task = asyncio.create_task(self._run(sample_fn), name="ai-anomaly-detector")
            logger.info("Anomaly detector started")

    def stop_loop(self) -> None:
        self._shutdown = True
        if self._task and not self._task.done():
            self._task.cancel()

    async def _run(self, sample_fn: SampleFn) -> None:
        while not self._shutdown:
            try:
                snapshot = await sample_fn()
                findings = self.evaluate(snapshot)
                await self._publish(findings)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.debug("Anomaly detector cycle failed: %s", exc)
            await asyncio.sleep(ANOMALY_POLL_SECONDS)

    def evaluate(self, snapshot: MetricSnapshot) -> list[AnomalyFinding]:
        findings: list[AnomalyFinding] = []
        max_score = 0.0
        for metric, value in snapshot.items():
            history = self._history[metric]
            if len(history) >= ANOMALY_MIN_SAMPLES:
                mean = statistics.mean(history)
                stddev = statistics.pstdev(history) if len(history) > 1 else 0.0
                score = 0.0 if stddev == 0 else abs((value - mean) / stddev)
                max_score = max(max_score, score)
                if score >= ANOMALY_Z_THRESHOLD:
                    severity = "critical" if score >= ANOMALY_Z_THRESHOLD * 1.5 else "warning"
                    findings.append(
                        AnomalyFinding(
                            metric=metric,
                            score=round(score, 3),
                            current=value,
                            mean=round(mean, 3),
                            stddev=round(stddev, 3),
                            severity=severity,
                            timestamp=time.time(),
                        )
                    )
            history.append(value)
        self._last_score = max_score
        try:
            ai_anomaly_score().add(max_score, {"source": "ai_runtime"})
        except Exception:
            pass
        return findings

    async def _publish(self, findings: list[AnomalyFinding]) -> None:
        if not findings:
            return

        try:
            ai_anomaly_events_total().add(len(findings), {"severity": findings[0].severity, "metric": findings[0].metric})
        except Exception:
            pass

        redis = self._get_redis()
        if not redis:
            logger.warning("Anomaly detector findings without Redis: %s", findings)
            return

        for finding in findings:
            try:
                await redis.xadd(
                    ANOMALY_STREAM_KEY,
                    {
                        "metric": finding.metric,
                        "score": str(finding.score),
                        "current": str(finding.current),
                        "mean": str(finding.mean),
                        "stddev": str(finding.stddev),
                        "severity": finding.severity,
                        "timestamp": str(finding.timestamp),
                    },
                )
            except Exception as exc:
                logger.debug("Anomaly detector publish failed: %s", exc)

    def _get_redis(self):
        try:
            from shared_state import get_redis_client
            return get_redis_client()
        except Exception:
            return None


async def build_runtime_snapshot() -> MetricSnapshot:
    snapshot: MetricSnapshot = {}

    try:
        from services.queue_manager import get_queue_manager
        qm = get_queue_manager()
        snapshot["queue_depth"] = float(await qm.get_queue_depth())
        snapshot["queue_active"] = float(await qm.get_active_count())
    except Exception:
        pass

    try:
        from services.websocket_manager import manager
        stats = manager.stats()
        snapshot["ws_active_connections"] = float(stats.get("active_connections", 0))
        snapshot["ws_messages_dropped"] = float(stats.get("total_messages_dropped", 0))
    except Exception:
        pass

    try:
        from services.provider_router import provider_router
        for provider, stat in provider_router.stats.items():
            snapshot[f"provider_error_rate:{provider}"] = float(stat.error_rate)
            snapshot[f"provider_timeout_rate:{provider}"] = float(stat.timeout_rate)
            snapshot[f"provider_p95_ms:{provider}"] = float(stat.p95_latency)
    except Exception:
        pass

    try:
        from services.feedback_loop import get_feedback_loop
        stats = await get_feedback_loop().get_stats()
        total = float(stats.get("total", 0) or 0)
        thumbs_down = float(stats.get("user_thumbs_down", 0) or 0)
        quality_fail = float(stats.get("quality_gate_fail", 0) or 0)
        snapshot["feedback_total"] = total
        snapshot["feedback_negative_ratio"] = (thumbs_down + quality_fail) / max(total, 1.0)
    except Exception:
        pass

    try:
        from services.drift_monitor import drift_monitor
        if drift_monitor.metrics_history.get("safety_intervention_rate"):
            snapshot["drift_safety_intervention_rate"] = float(drift_monitor.metrics_history["safety_intervention_rate"][-1])
        if drift_monitor.metrics_history.get("format_error_rate"):
            snapshot["drift_format_error_rate"] = float(drift_monitor.metrics_history["format_error_rate"][-1])
        if drift_monitor.metrics_history.get("latency"):
            snapshot["drift_latency_ms"] = float(drift_monitor.metrics_history["latency"][-1])
    except Exception:
        pass

    return snapshot


_detector: Optional[AnomalyDetector] = None


def get_anomaly_detector() -> AnomalyDetector:
    global _detector
    if _detector is None:
        _detector = AnomalyDetector()
    return _detector


def start_anomaly_detection_loop() -> None:
    get_anomaly_detector().start_loop(build_runtime_snapshot)


def stop_anomaly_detection_loop() -> None:
    if _detector is not None:
        _detector.stop_loop()
