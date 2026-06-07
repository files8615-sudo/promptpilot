"""
sre_operations.runbooks
=======================
Automated operational runbooks for SREs.

Provides declarative, executable runbooks for common mitigation scenarios.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Callable


logger = logging.getLogger("sre_runbooks")


@dataclass
class RunbookStep:
    name: str
    description: str
    action: Callable[..., bool]  # Returns True if successful


@dataclass
class Runbook:
    id: str
    title: str
    description: str
    trigger_conditions: List[str]
    steps: List[RunbookStep]

    def execute(self, **context) -> bool:
        """Executes the runbook steps sequentially."""
        logger.warning(f"Executing RUNBOOK {self.id}: {self.title}")
        success = True
        for step in self.steps:
            logger.info(f" -> Step: {step.name}")
            try:
                result = step.action(**context)
                if not result:
                    logger.error(f"    Failed at step: {step.name}")
                    success = False
                    break
                logger.info("    Success.")
            except Exception as e:
                logger.error(f"    Exception at step {step.name}: {e}")
                success = False
                break
        
        return success


# ─────────────────────────────────────────────
# Actions for Runbooks (Mocked for architecture)
# ─────────────────────────────────────────────

def _action_isolate_provider(provider_id: str = None, **kwargs) -> bool:
    if not provider_id: return False
    logger.warning(f"[ACTION] Isolating provider {provider_id} from routing engine.")
    # In a real system, this would call routing_engine to force close circuit breaker
    return True

def _action_enable_degradation(**kwargs) -> bool:
    logger.warning("[ACTION] Forcing system into CRITICAL degradation mode.")
    from .degradation import graceful_degradation
    graceful_degradation.force_degradation_level(2) # 2 = CRITICAL
    return True

def _action_shift_traffic(target_region: str = None, **kwargs) -> bool:
    if not target_region: return False
    logger.warning(f"[ACTION] Shifting 100% traffic to region: {target_region}")
    from .failover import regional_failover
    regional_failover.initiate_failover(target_region, "Automated runbook execution")
    return True

def _action_notify_slack(channel: str = "#sre-alerts", message: str = "", **kwargs) -> bool:
    logger.info(f"[ACTION] Sending Slack notification to {channel}: {message}")
    return True


# ─────────────────────────────────────────────
# Predefined Runbooks
# ─────────────────────────────────────────────

RUNBOOKS = [
    Runbook(
        id="RB-SEV1-PROVIDER-OUTAGE",
        title="Handle Primary LLM Provider Outage",
        description="Isolates a failing LLM provider and drops non-essential features.",
        trigger_conditions=["provider_error_rate_spike", "latency_sli_breach"],
        steps=[
            RunbookStep("Isolate Provider", "Force circuit breaker open", _action_isolate_provider),
            RunbookStep("Enable Degradation", "Disable background tasks to save tokens", _action_enable_degradation),
            RunbookStep("Notify Team", "Alert SRE channel", lambda **k: _action_notify_slack(message="Provider isolated", **k))
        ]
    ),
    Runbook(
        id="RB-SEV1-REGION-FAILURE",
        title="Execute Regional Failover",
        description="Shifts all traffic to the DR region when primary region fails.",
        trigger_conditions=["region_unreachable", "critical_infrastructure_failure"],
        steps=[
            RunbookStep("Shift Traffic", "Update global DNS/LB routing", _action_shift_traffic),
            RunbookStep("Notify Incident Commanders", "Alert #incidents", lambda **k: _action_notify_slack(channel="#incidents", message="Regional failover initiated", **k))
        ]
    )
]

def get_runbook(runbook_id: str) -> Optional[Runbook]:
    for rb in RUNBOOKS:
        if rb.id == runbook_id:
            return rb
    return None
