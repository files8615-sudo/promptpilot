import logging
from .incident_manager import incident_manager, AlertSeverity

logger = logging.getLogger(__name__)

class SLOPipeline:
    """
    Tracks Service Level Objectives continuously and calculates error budget burn rates.
    """
    def __init__(self):
        # Tracking metrics in a rolling window format
        self.metrics = {
            "p95_latency_ms": 0.0,
            "error_rate_pct": 0.0,
            "cache_hit_pct": 0.0,
            "premium_escalation_pct": 0.0
        }

    async def ingest_metric_batch(self, batch_stats: dict):
        """
        Called by a background worker aggregating the telemetry warehouse.
        """
        self.metrics.update(batch_stats)
        await self._evaluate_slos()

    async def _evaluate_slos(self):
        # Evaluate SLO: p95 latency < 4000ms
        if self.metrics.get("p95_latency_ms", 0) > 4000:
            await incident_manager.trigger_alert(
                alert_type="slo_breach_latency",
                severity=AlertSeverity.CRITICAL,
                context={"p95": self.metrics["p95_latency_ms"]}
            )

        # Evaluate SLO: Retry Storm Rate < 3% (represented as error_rate_pct proxy)
        if self.metrics.get("error_rate_pct", 0) > 3.0:
            await incident_manager.trigger_alert(
                alert_type="slo_breach_error_rate",
                severity=AlertSeverity.CRITICAL,
                context={"error_rate": self.metrics["error_rate_pct"]}
            )

slo_pipeline = SLOPipeline()
