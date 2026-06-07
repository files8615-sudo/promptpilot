"""
Incident Severity Matrix — Formal SEV-1 through SEV-4 classification.

Provides a structured framework for classifying incidents, defining
response procedures, escalation timelines, and communication templates.
Aligned with Google SRE incident management practices.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional

logger = logging.getLogger(__name__)


class IncidentSeverity(str, Enum):
    SEV1 = "SEV-1"   # Critical — service down, data at risk
    SEV2 = "SEV-2"   # High — SLO breach, major degradation
    SEV3 = "SEV-3"   # Medium — partial outage, degraded perf
    SEV4 = "SEV-4"   # Low — minor issue, no user impact


@dataclass
class SeverityLevel:
    sev: IncidentSeverity
    label: str
    response_time_minutes: int       # Time to first responder acknowledgement
    escalation_minutes: int          # Time to escalate if unresolved
    required_responders: List[str]   # Roles that must be paged
    communication_cadence_minutes: int  # How often to update stakeholders
    triggers: List[str]              # Conditions that classify as this SEV
    postmortem_required: bool
    postmortem_deadline_hours: int   # Hours after resolution to publish draft
    examples: List[str]


# ── SEV Matrix ─────────────────────────────────────────────────────────────────

SEV_MATRIX: dict[IncidentSeverity, SeverityLevel] = {

    IncidentSeverity.SEV1: SeverityLevel(
        sev=IncidentSeverity.SEV1,
        label="Critical",
        response_time_minutes=5,
        escalation_minutes=15,
        required_responders=["on-call-engineer", "engineering-lead", "vp-engineering"],
        communication_cadence_minutes=15,
        triggers=[
            "billing service unavailable",
            "auth service unavailable",
            "data loss confirmed or suspected",
            "full platform outage (API error rate > 50% for 5+ minutes)",
            "security breach confirmed",
            "wallet balance corruption detected",
            "control plane down > 5 minutes",
            "HMAC audit chain integrity failure",
        ],
        postmortem_required=True,
        postmortem_deadline_hours=24,
        examples=[
            "Billing database unreachable — all payments failing",
            "JWT signing key rotation caused all auth to fail",
            "Duplicate charge bug detected in wallet service",
        ],
    ),

    IncidentSeverity.SEV2: SeverityLevel(
        sev=IncidentSeverity.SEV2,
        label="High",
        response_time_minutes=15,
        escalation_minutes=30,
        required_responders=["on-call-engineer", "engineering-lead"],
        communication_cadence_minutes=30,
        triggers=[
            "SLO breach sustained > 10 minutes",
            "API error rate 5-50% for 5+ minutes",
            "LLM routing degraded — single provider outage with no fallback",
            "p95 latency > 2x SLO target for 10+ minutes",
            "semantic cache miss rate > 80% for 10+ minutes",
            "billing events queued but not processing",
            "WebSocket delivery failures > 10%",
            "spend circuit breaker FREEZE state triggered",
        ],
        postmortem_required=True,
        postmortem_deadline_hours=48,
        examples=[
            "OpenAI API degraded, fallback to Groq activated",
            "Redis queue consumer lagging > 1000 messages",
            "p95 latency at 4500ms vs 2500ms target",
        ],
    ),

    IncidentSeverity.SEV3: SeverityLevel(
        sev=IncidentSeverity.SEV3,
        label="Medium",
        response_time_minutes=30,
        escalation_minutes=120,
        required_responders=["on-call-engineer"],
        communication_cadence_minutes=60,
        triggers=[
            "single LLM provider degraded with successful fallback",
            "elevated error rate < 5% for < 30 minutes",
            "performance regression not exceeding SLO",
            "non-critical feature unavailable",
            "chaos scenario triggered unexpectedly in production",
            "spend WARNING threshold crossed (80% of cap)",
            "SOC threat score > 70 for a tenant",
            "control plane health score < 75",
        ],
        postmortem_required=False,
        postmortem_deadline_hours=72,
        examples=[
            "Groq provider rate-limited, traffic shifted to OpenAI",
            "Semantic cache eviction spike causing 200ms latency increase",
            "Specific tenant's quota showing drift from expected",
        ],
    ),

    IncidentSeverity.SEV4: SeverityLevel(
        sev=IncidentSeverity.SEV4,
        label="Low",
        response_time_minutes=240,   # Next business day acceptable
        escalation_minutes=1440,
        required_responders=["on-call-engineer"],
        communication_cadence_minutes=480,
        triggers=[
            "non-user-facing monitoring alert",
            "scheduled maintenance window issue",
            "documentation or tooling problem",
            "flaky test in CI pipeline",
            "performance improvement opportunity identified",
            "dependency version security advisory (low/medium CVE)",
            "observability gap identified",
        ],
        postmortem_required=False,
        postmortem_deadline_hours=168,  # 1 week
        examples=[
            "Grafana dashboard showing incorrect metric label",
            "CI pipeline timing out occasionally on load tests",
            "README documentation out of date",
        ],
    ),
}


# ── Classification Logic ───────────────────────────────────────────────────────


def classify_incident(description: str, error_rate_pct: Optional[float] = None,
                       latency_p95_ms: Optional[int] = None,
                       affected_services: Optional[List[str]] = None) -> IncidentSeverity:
    """
    Auto-classify incident severity from description and metrics.
    Returns the most severe applicable classification.

    This is a heuristic helper — human override always takes precedence.
    """
    desc_lower = description.lower()

    # SEV-1 triggers
    sev1_keywords = [
        "data loss", "corruption", "breach", "billing unavailable",
        "auth down", "auth unavailable", "platform down", "full outage",
        "hmac failure", "integrity failure", "wallet corruption",
    ]
    if any(kw in desc_lower for kw in sev1_keywords):
        return IncidentSeverity.SEV1

    if error_rate_pct is not None and error_rate_pct > 50:
        return IncidentSeverity.SEV1

    # SEV-2 triggers
    sev2_keywords = [
        "slo breach", "degraded routing", "no fallback", "circuit breaker freeze",
        "billing queue", "websocket failures",
    ]
    if any(kw in desc_lower for kw in sev2_keywords):
        return IncidentSeverity.SEV2

    if error_rate_pct is not None and error_rate_pct > 5:
        return IncidentSeverity.SEV2

    if latency_p95_ms is not None and latency_p95_ms > 5000:
        return IncidentSeverity.SEV2

    # SEV-3 triggers
    sev3_keywords = [
        "provider degraded", "elevated error", "performance regression",
        "spend warning", "threat score", "health score",
    ]
    if any(kw in desc_lower for kw in sev3_keywords):
        return IncidentSeverity.SEV3

    if error_rate_pct is not None and error_rate_pct > 1:
        return IncidentSeverity.SEV3

    return IncidentSeverity.SEV4


def get_response_template(sev: IncidentSeverity, incident_id: str, description: str) -> str:
    """Generate an initial incident response message for the given severity."""
    level = SEV_MATRIX[sev]
    return (
        f"🚨 **{sev.value} INCIDENT — {level.label.upper()}** | ID: {incident_id}\n\n"
        f"**Description:** {description}\n\n"
        f"**Response SLA:** First responder within {level.response_time_minutes} minutes\n"
        f"**Escalation:** Auto-escalate at {level.escalation_minutes} minutes if unresolved\n"
        f"**Required:** {', '.join(level.required_responders)}\n"
        f"**Updates:** Every {level.communication_cadence_minutes} minutes until resolved\n\n"
        f"Please acknowledge in #incidents channel."
    )


def get_severity_for_service_breach(service: str) -> IncidentSeverity:
    """Return the expected severity when a given service's SLO is breached."""
    from services.reliability.slo_catalog import get_slo_for_service
    slo = get_slo_for_service(service)
    if not slo:
        return IncidentSeverity.SEV3
    sev_map = {
        "SEV-1": IncidentSeverity.SEV1,
        "SEV-2": IncidentSeverity.SEV2,
        "SEV-3": IncidentSeverity.SEV3,
        "SEV-4": IncidentSeverity.SEV4,
    }
    return sev_map.get(slo.severity_on_breach, IncidentSeverity.SEV3)
