import logging
from enum import Enum
import time
from typing import Dict, Any

logger = logging.getLogger(__name__)

class AlertSeverity(Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"

class IncidentManager:
    """
    Manages alerting and deduplication.
    Uses an in-memory or Redis-backed sliding window to prevent alert storms.
    """
    def __init__(self):
        self._alert_history: Dict[str, float] = {}
        self.DEDUPLICATION_WINDOW_SEC = 900  # 15 minutes
        self._active_outages = set()
        
    async def trigger_alert(self, alert_type: str, severity: AlertSeverity, context: Dict[str, Any], burn_rate: float = 1.0):
        # Escalate severity based on burn rate
        if burn_rate >= 10.0 and severity == AlertSeverity.WARNING:
            severity = AlertSeverity.CRITICAL
            logger.warning(f"Escalated {alert_type} to CRITICAL due to extreme burn rate ({burn_rate}x)")

        # Dependency-aware alert grouping (suppress derivative alerts if root outage is active)
        if alert_type == "openai_outage":
            self._active_outages.add("openai")
            
        if alert_type in ["retry_storm", "latency_spike", "premium_collapse"] and context.get("provider") in self._active_outages:
            logger.debug(f"Suppressed derivative alert {alert_type} due to active root outage for {context.get('provider')}")
            return False

        now = time.time()
        last_triggered = self._alert_history.get(alert_type, 0)

        
        if now - last_triggered < self.DEDUPLICATION_WINDOW_SEC:
            logger.debug(f"Suppressed duplicate alert {alert_type}")
            return False
            
        self._alert_history[alert_type] = now
        
        # Route to PagerDuty or Slack based on severity
        if severity == AlertSeverity.CRITICAL:
            await self._dispatch_pagerduty(alert_type, context)
        elif severity == AlertSeverity.WARNING:
            await self._dispatch_slack(alert_type, context)
            
        logger.error(f"[INCIDENT] {severity.name} - {alert_type}: {context}")
        return True
        
    async def _dispatch_pagerduty(self, alert_type: str, context: dict):
        # Implementation for PagerDuty webhook
        pass
        
    async def _dispatch_slack(self, alert_type: str, context: dict):
        # Implementation for Slack webhook
        pass

incident_manager = IncidentManager()
