"""Observability & Alerting Service for Billing System

Responsibilities:
1. Metrics collection (counters, gauges, histograms)
2. Health checks (Redis, DB, worker health)
3. Alert generation (drift, reconciliation failures, outbox backlog)
4. Integration hooks for PagerDuty, Slack, Datadog

Metrics exported to Prometheus + Grafana dashboards.
"""
import logging
import asyncio
from datetime import datetime, timezone, timedelta
from typing import Dict, Optional, List
from enum import Enum

from database.models import AsyncSessionLocal
from sqlalchemy import text

logger = logging.getLogger(__name__)


class AlertSeverity(Enum):
    """Alert severity levels for routing."""
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class Alert:
    """Alert object for internal circulation."""
    
    def __init__(
        self,
        name: str,
        severity: AlertSeverity,
        message: str,
        details: Optional[Dict] = None,
        timestamp: Optional[datetime] = None,
    ):
        self.name = name
        self.severity = severity
        self.message = message
        self.details = details or {}
        self.timestamp = timestamp or datetime.now(timezone.utc)
    
    def to_dict(self) -> dict:
        return {
            'name': self.name,
            'severity': self.severity.value,
            'message': self.message,
            'details': self.details,
            'timestamp': self.timestamp.isoformat(),
        }


class BillingHealthCheck:
    """Health check runner for billing system."""
    
    def __init__(self):
        self.alerts: List[Alert] = []
    
    async def check_all(self) -> Dict[str, bool]:
        """Run all health checks. Returns: {check_name: is_healthy}."""
        results = {}
        self.alerts = []
        
        results['db_connectivity'] = await self._check_db()
        results['redis_connectivity'] = await self._check_redis()
        results['outbox_backlog'] = await self._check_outbox_backlog()
        results['reconciliation_age'] = await self._check_reconciliation_age()
        
        return results
    
    async def _check_db(self) -> bool:
        """Check database connectivity."""
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(text("SELECT 1"))
                return result.scalar() == 1
        except Exception as exc:
            logger.error("DB health check failed: %s", exc)
            self.alerts.append(Alert(
                "db_unavailable",
                AlertSeverity.CRITICAL,
                "Database connectivity check failed",
                {'error': str(exc)},
            ))
            return False
    
    async def _check_redis(self) -> bool:
        """Check Redis connectivity."""
        try:
            from shared_state import get_queue_redis_client
            r = get_queue_redis_client()
            if r is None:
                raise RuntimeError("Redis client unavailable")
            # Ping Redis
            await asyncio.wait_for(r.ping(), timeout=1.0)
            return True
        except Exception as exc:
            logger.error("Redis health check failed: %s", exc)
            self.alerts.append(Alert(
                "redis_unavailable",
                AlertSeverity.CRITICAL,
                "Redis connectivity check failed",
                {'error': str(exc)},
            ))
            return False
    
    async def _check_outbox_backlog(self) -> bool:
        """Check outbox backlog size. Alert if > 1000 pending."""
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(text(
                    "SELECT COUNT(*) FROM billing_outbox WHERE status = 'pending' AND available_at <= now()"
                ))
                pending_count = result.scalar() or 0
                
                if pending_count > 1000:
                    self.alerts.append(Alert(
                        "outbox_backlog_high",
                        AlertSeverity.WARNING,
                        f"Outbox has {pending_count} pending entries",
                        {'pending_count': pending_count},
                    ))
                    return False
                return True
        except Exception as exc:
            logger.error("Outbox backlog check failed: %s", exc)
            return False
    
    async def _check_reconciliation_age(self) -> bool:
        """Check when last successful reconciliation ran. Alert if > 24 hours."""
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(text(
                    "SELECT MAX(checked_at) FROM reconciliation_audit WHERE is_drifted = false"
                ))
                last_success = result.scalar()
                
                if last_success is None:
                    self.alerts.append(Alert(
                        "reconciliation_never_ran",
                        AlertSeverity.WARNING,
                        "No successful reconciliation found",
                    ))
                    return False
                
                age = datetime.now(timezone.utc) - last_success
                if age > timedelta(hours=24):
                    self.alerts.append(Alert(
                        "reconciliation_stale",
                        AlertSeverity.WARNING,
                        f"Last successful reconciliation was {age.total_seconds() / 3600:.1f} hours ago",
                        {'age_hours': age.total_seconds() / 3600},
                    ))
                    return False
                return True
        except Exception as exc:
            logger.error("Reconciliation age check failed: %s", exc)
            return False


class AlertManager:
    """Manages alert routing to external services (PagerDuty, Slack, etc.)."""
    
    async def route_alerts(self, alerts: List[Alert]) -> None:
        """Route alerts to appropriate channels based on severity."""
        for alert in alerts:
            if alert.severity == AlertSeverity.CRITICAL:
                await self._send_pagerduty(alert)
            elif alert.severity == AlertSeverity.WARNING:
                await self._send_slack_warning(alert)
            else:
                logger.info("Alert: %s", alert.message)
    
    async def _send_pagerduty(self, alert: Alert) -> None:
        """Send critical alert to PagerDuty."""
        logger.error("PAGERDUTY: %s — %s", alert.name, alert.message)
        # TODO: integrate with PagerDuty API
        # import httpx
        # async with httpx.AsyncClient() as client:
        #     await client.post("https://events.pagerduty.com/v2/enqueue", json={...})
    
    async def _send_slack_warning(self, alert: Alert) -> None:
        """Send warning to Slack channel."""
        logger.warning("SLACK: %s — %s", alert.name, alert.message)
        # TODO: integrate with Slack Webhook
        # import httpx
        # async with httpx.AsyncClient() as client:
        #     await client.post(SLACK_WEBHOOK_URL, json={...})


async def run_observability_loop(poll_interval: int = 60) -> None:
    """Continuous observability loop: health checks + alerting."""
    health_check = BillingHealthCheck()
    alert_manager = AlertManager()
    
    while True:
        try:
            # Run health checks
            results = await health_check.check_all()
            overall_health = all(results.values())
            
            logger.info(
                "Health check: db=%s redis=%s outbox=%s reconcile=%s [overall=%s]",
                results.get('db_connectivity'),
                results.get('redis_connectivity'),
                results.get('outbox_backlog'),
                results.get('reconciliation_age'),
                "HEALTHY" if overall_health else "DEGRADED",
            )
            
            # Route alerts
            if health_check.alerts:
                await alert_manager.route_alerts(health_check.alerts)
            
        except Exception:
            logger.exception("Observability loop error")
        
        await asyncio.sleep(poll_interval)


# ── Prometheus Metrics Endpoint ──────────────────────────────────────────────

async def get_prometheus_metrics() -> str:
    """Generate Prometheus text format metrics for scraping."""
    lines = []
    
    try:
        async with AsyncSessionLocal() as db:
            # Ledger write counts
            result = await db.execute(text("SELECT COUNT(*) FROM financial_ledger"))
            financial_count = result.scalar() or 0
            lines.append(f"billing_financial_ledger_writes_total {financial_count}")
            
            result = await db.execute(text("SELECT COUNT(*) FROM energy_ledger"))
            energy_count = result.scalar() or 0
            lines.append(f"billing_energy_ledger_writes_total {energy_count}")
            
            # Pending outbox
            result = await db.execute(text(
                "SELECT COUNT(*) FROM billing_outbox WHERE status = 'pending' AND available_at <= now()"
            ))
            pending = result.scalar() or 0
            lines.append(f"billing_outbox_pending_count {pending}")
            
            # Drifted wallets (recent)
            result = await db.execute(text(
                "SELECT COUNT(*) FROM reconciliation_audit WHERE is_drifted = true "
                "AND checked_at > now() - interval '24 hours'"
            ))
            drifted = result.scalar() or 0
            lines.append(f"billing_drifted_wallets_24h {drifted}")
            
            # Average drift magnitude (recent)
            result = await db.execute(text(
                "SELECT AVG(drift) FROM reconciliation_audit "
                "WHERE checked_at > now() - interval '24 hours'"
            ))
            avg_drift = result.scalar() or 0
            lines.append(f"billing_avg_drift_points_24h {avg_drift:.1f}")
    
    except Exception as exc:
        logger.warning("Failed to generate Prometheus metrics: %s", exc)
    
    return "\n".join(lines)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_observability_loop())
