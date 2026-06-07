"""
sre_operations.incident_response
================================
Incident Lifecycle Orchestrator and Escalation Policies.

Manages automated and manual incidents, moving them through standard states
(DETECTED -> TRIAGE -> MITIGATED -> RESOLVED -> POSTMORTEM). Handles automated
paging via escalation policies based on severity levels (SEV1 - SEV5).
"""
from __future__ import annotations

import time
import uuid
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Callable


class IncidentState(str, Enum):
    DETECTED   = "detected"
    TRIAGE     = "triage"
    MITIGATED  = "mitigated"
    RESOLVED   = "resolved"
    POSTMORTEM = "postmortem"
    CLOSED     = "closed"


class Severity(str, Enum):
    SEV1 = "SEV1" # Critical business impact, immediate paging
    SEV2 = "SEV2" # High impact, degraded service
    SEV3 = "SEV3" # Minor impact, localized
    SEV4 = "SEV4" # Low impact, non-critical
    SEV5 = "SEV5" # Trivial/informational


@dataclass
class OnCallRotation:
    name: str
    primary_email: str
    secondary_email: str
    pager_id: str


@dataclass
class EscalationPolicy:
    name: str
    severity_levels: List[Severity]
    delay_minutes: int
    target_rotation: OnCallRotation


@dataclass
class Incident:
    id: str
    title: str
    severity: Severity
    state: IncidentState
    description: str
    opened_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    resolved_at: Optional[float] = None
    mitigated_at: Optional[float] = None
    assigned_to: Optional[str] = None
    timeline: List[Dict[str, str]] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)

    def add_timeline_event(self, message: str, author: str = "system"):
        self.timeline.append({
            "ts": time.time(),
            "author": author,
            "message": message
        })
        self.updated_at = time.time()


# ─────────────────────────────────────────────
# Default Escalation Policies
# ─────────────────────────────────────────────

CORE_API_ROTATION = OnCallRotation(
    name="Core API SRE",
    primary_email="api-oncall-primary@company.com",
    secondary_email="api-oncall-secondary@company.com",
    pager_id="PAGER-API-01"
)

ESCALATION_POLICIES = [
    EscalationPolicy("Immediate Page", [Severity.SEV1, Severity.SEV2], 0, CORE_API_ROTATION),
    EscalationPolicy("Next Business Day", [Severity.SEV3, Severity.SEV4], 1440, CORE_API_ROTATION),
]


class IncidentOrchestrator:
    """Manages the full lifecycle of system incidents."""

    def __init__(self):
        self._lock = threading.RLock()
        self._incidents: Dict[str, Incident] = {}
        self._escalation_log: List[Dict] = []

    def declare_incident(self, title: str, severity: Severity, description: str, tags: List[str] = None) -> Incident:
        """Declare a new incident (automated or manual)."""
        inc_id = f"INC-{str(uuid.uuid4())[:8].upper()}"
        inc = Incident(
            id=inc_id,
            title=title,
            severity=severity,
            state=IncidentState.DETECTED,
            description=description,
            tags=tags or []
        )
        inc.add_timeline_event(f"Incident declared with severity {severity.value}")
        
        with self._lock:
            self._incidents[inc_id] = inc
            
        self._trigger_escalation(inc)
        return inc

    def update_state(self, incident_id: str, new_state: IncidentState, reason: str, author: str = "system") -> Incident:
        """Transition an incident to a new state."""
        with self._lock:
            if incident_id not in self._incidents:
                raise ValueError(f"Incident {incident_id} not found")
            
            inc = self._incidents[incident_id]
            old_state = inc.state
            inc.state = new_state
            
            if new_state == IncidentState.MITIGATED and not inc.mitigated_at:
                inc.mitigated_at = time.time()
            if new_state == IncidentState.RESOLVED and not inc.resolved_at:
                inc.resolved_at = time.time()
                
            inc.add_timeline_event(f"State transition: {old_state.value} -> {new_state.value} ({reason})", author)
            return inc

    def _trigger_escalation(self, incident: Incident) -> None:
        """Evaluate escalation policies and dispatch pages/alerts."""
        for policy in ESCALATION_POLICIES:
            if incident.severity in policy.severity_levels:
                # In a real system, this integrates with PagerDuty / OpsGenie
                action = f"PAGE {policy.target_rotation.pager_id} via {policy.name} policy"
                with self._lock:
                    self._escalation_log.append({
                        "ts": time.time(),
                        "incident_id": incident.id,
                        "action": action
                    })
                incident.add_timeline_event(f"Escalation triggered: {action}")
                
    def list_active_incidents(self) -> List[Incident]:
        with self._lock:
            return [
                inc for inc in self._incidents.values() 
                if inc.state not in (IncidentState.CLOSED, IncidentState.RESOLVED)
            ]


# Module-level singleton
incident_orchestrator = IncidentOrchestrator()
