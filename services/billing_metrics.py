"""Billing Metrics & Observability Service

Exposes Prometheus-style metrics for:
- Ledger writes (financial_ledger, energy_ledger insertions)
- Reconciliation drift detection
- Wallet balance anomalies
- Outbox latency and throughput
- Risk engine decisions
- Cache hit rates by layer

Integrate with Prometheus / Grafana for dashboards and alerts.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Optional

logger = logging.getLogger(__name__)


@dataclass
class BillingMetric:
    """Single metric observation."""
    name: str
    value: float
    timestamp: datetime
    labels: Dict[str, str]  # e.g., {"user_id": "123", "ledger": "financial"}


class BillingMetricsCollector:
    """In-memory metrics collector (replace with Prometheus client library in production)."""
    
    def __init__(self):
        # Counters (monotonically increasing)
        self.ledger_writes_total = 0  # total financial_ledger + energy_ledger writes
        self.financial_ledger_writes_total = 0
        self.energy_ledger_writes_total = 0
        self.reconciliation_drifts_total = 0
        self.outbox_published_total = 0
        self.outbox_failed_total = 0
        
        # Gauges (current state)
        self.pending_outbox_count = 0
        self.drifted_wallets_current = 0
        self.average_reconciliation_delta_points = 0.0
        
        # Histograms (latencies)
        self.outbox_latencies = []  # recent latency samples
        self.reconciliation_duration_ms = 0.0
    
    def increment_ledger_write(self, ledger_type: str = "financial") -> None:
        """Record a ledger write."""
        self.ledger_writes_total += 1
        if ledger_type == "financial":
            self.financial_ledger_writes_total += 1
        elif ledger_type == "energy":
            self.energy_ledger_writes_total += 1
    
    def record_outbox_published(self, latency_ms: float) -> None:
        """Record a successful outbox publish."""
        self.outbox_published_total += 1
        self.outbox_latencies.append(latency_ms)
        # Keep only recent 100 samples
        if len(self.outbox_latencies) > 100:
            self.outbox_latencies.pop(0)
    
    def record_outbox_failed(self) -> None:
        """Record an outbox publish failure."""
        self.outbox_failed_total += 1
    
    def record_reconciliation_drift(self, drift_count: int) -> None:
        """Record reconciliation results."""
        self.reconciliation_drifts_total += drift_count
    
    def set_pending_outbox_count(self, count: int) -> None:
        """Update gauge for pending outbox rows."""
        self.pending_outbox_count = count
    
    def set_drifted_wallets(self, count: int, avg_delta: float) -> None:
        """Update gauge for drifted wallets."""
        self.drifted_wallets_current = count
        self.average_reconciliation_delta_points = avg_delta
    
    def set_reconciliation_duration(self, duration_ms: float) -> None:
        """Record time taken for full reconciliation job."""
        self.reconciliation_duration_ms = duration_ms
    
    def get_outbox_latency_percentile(self, percentile: int = 95) -> Optional[float]:
        """Get P95 latency from recent samples."""
        if not self.outbox_latencies:
            return None
        sorted_latencies = sorted(self.outbox_latencies)
        idx = int(len(sorted_latencies) * percentile / 100.0)
        return sorted_latencies[min(idx, len(sorted_latencies) - 1)]
    
    def to_prometheus_text(self) -> str:
        """Render metrics in Prometheus text format."""
        lines = []
        lines.append("# HELP billing_ledger_writes_total Total ledger writes")
        lines.append("# TYPE billing_ledger_writes_total counter")
        lines.append(f"billing_ledger_writes_total{{type=\"financial\"}} {self.financial_ledger_writes_total}")
        lines.append(f"billing_ledger_writes_total{{type=\"energy\"}} {self.energy_ledger_writes_total}")
        
        lines.append("# HELP billing_outbox_published_total Outbox entries published to Redis")
        lines.append("# TYPE billing_outbox_published_total counter")
        lines.append(f"billing_outbox_published_total {self.outbox_published_total}")
        
        lines.append("# HELP billing_outbox_failed_total Failed outbox publishes")
        lines.append("# TYPE billing_outbox_failed_total counter")
        lines.append(f"billing_outbox_failed_total {self.outbox_failed_total}")
        
        lines.append("# HELP billing_pending_outbox_count Current pending outbox rows")
        lines.append("# TYPE billing_pending_outbox_count gauge")
        lines.append(f"billing_pending_outbox_count {self.pending_outbox_count}")
        
        lines.append("# HELP billing_drifted_wallets_count Wallets with reconciliation drift")
        lines.append("# TYPE billing_drifted_wallets_count gauge")
        lines.append(f"billing_drifted_wallets_count {self.drifted_wallets_current}")
        
        lines.append("# HELP billing_reconciliation_delta_avg Average drift in points")
        lines.append("# TYPE billing_reconciliation_delta_avg gauge")
        lines.append(f"billing_reconciliation_delta_avg {self.average_reconciliation_delta_points}")
        
        p95 = self.get_outbox_latency_percentile(95)
        if p95 is not None:
            lines.append("# HELP billing_outbox_latency_p95_ms P95 outbox publish latency")
            lines.append("# TYPE billing_outbox_latency_p95_ms gauge")
            lines.append(f"billing_outbox_latency_p95_ms {p95:.1f}")
        
        return "\n".join(lines)


# Global singleton instance
_metrics_collector = BillingMetricsCollector()


def get_metrics_collector() -> BillingMetricsCollector:
    """Get the global metrics collector instance."""
    return _metrics_collector


# Convenience functions for direct use
def record_ledger_write(ledger_type: str = "financial") -> None:
    """Record a ledger write event."""
    _metrics_collector.increment_ledger_write(ledger_type)


def record_outbox_published(latency_ms: float = 0.0) -> None:
    """Record successful outbox publish."""
    _metrics_collector.record_outbox_published(latency_ms)


def record_outbox_failed() -> None:
    """Record failed outbox publish."""
    _metrics_collector.record_outbox_failed()
