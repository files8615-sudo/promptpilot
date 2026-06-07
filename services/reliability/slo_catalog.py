"""
Formal SLO Catalog — per-service availability and latency targets.

Extends the existing SLODefinition system in slo_management/slo_service.py
with canonical per-service targets required for enterprise certification.

Enterprise targets:
  Routing        99.95%  — 21.6 min downtime/month allowed
  Billing        99.99%  — 4.3 min downtime/month allowed
  Events/Streams 99.90%  — 43.8 min downtime/month allowed
  Control Plane  99.95%  — 21.6 min downtime/month allowed
  Auth           99.99%  — 4.3 min downtime/month allowed
  Semantic Cache 99.50%  — 3.6 hr downtime/month allowed
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class ServiceSLO:
    """Canonical SLO definition for a named platform service."""
    service: str
    availability_target_pct: float   # e.g. 99.95
    window_days: int                 # rolling measurement window
    p95_latency_ms: Optional[int]    # p95 latency target in ms (None if N/A)
    p99_latency_ms: Optional[int]    # p99 latency target in ms (None if N/A)
    error_budget_minutes_per_month: float   # computed from target
    team_owner: str
    severity_on_breach: str          # 'SEV-1' | 'SEV-2' | 'SEV-3'
    description: str

    @property
    def allowed_error_rate(self) -> float:
        """Fraction of requests that may fail (e.g. 0.0005 for 99.95%)."""
        return (100.0 - self.availability_target_pct) / 100.0

    @property
    def monthly_downtime_budget_seconds(self) -> float:
        """Total seconds of allowed downtime in a 30-day month."""
        return self.error_budget_minutes_per_month * 60.0

    def to_dict(self) -> dict:
        return {
            "service": self.service,
            "availability_target_pct": self.availability_target_pct,
            "window_days": self.window_days,
            "p95_latency_ms": self.p95_latency_ms,
            "p99_latency_ms": self.p99_latency_ms,
            "error_budget_minutes_per_month": round(self.error_budget_minutes_per_month, 2),
            "monthly_downtime_budget_seconds": round(self.monthly_downtime_budget_seconds, 1),
            "team_owner": self.team_owner,
            "severity_on_breach": self.severity_on_breach,
            "description": self.description,
        }


def _budget_minutes(target_pct: float, month_days: int = 30) -> float:
    """Compute allowed downtime in minutes for a month given SLO target."""
    total_minutes = month_days * 24 * 60
    error_fraction = (100.0 - target_pct) / 100.0
    return total_minutes * error_fraction


# ── Canonical SLO Catalog ──────────────────────────────────────────────────────

SLO_CATALOG: dict[str, ServiceSLO] = {

    "routing": ServiceSLO(
        service="routing",
        availability_target_pct=99.95,
        window_days=30,
        p95_latency_ms=2500,
        p99_latency_ms=4500,
        error_budget_minutes_per_month=_budget_minutes(99.95),
        team_owner="platform",
        severity_on_breach="SEV-2",
        description=(
            "LLM routing decisions: provider selection, cost scoring, fallback chain. "
            "Measured as fraction of routing decisions returning a valid provider "
            "within p95 latency threshold."
        ),
    ),

    "billing": ServiceSLO(
        service="billing",
        availability_target_pct=99.99,
        window_days=30,
        p95_latency_ms=500,
        p99_latency_ms=1000,
        error_budget_minutes_per_month=_budget_minutes(99.99),
        team_owner="billing",
        severity_on_breach="SEV-1",
        description=(
            "Billing event processing, wallet debits, and invoice generation. "
            "Zero tolerance for lost billing events. Any billing failure is P0. "
            "Measured as fraction of billing events successfully persisted and processed."
        ),
    ),

    "events": ServiceSLO(
        service="events",
        availability_target_pct=99.90,
        window_days=30,
        p95_latency_ms=1000,
        p99_latency_ms=2000,
        error_budget_minutes_per_month=_budget_minutes(99.90),
        team_owner="platform",
        severity_on_breach="SEV-2",
        description=(
            "Redis Streams event bus: async job processing, billing outbox, "
            "SSE/WebSocket delivery. Measured as fraction of events delivered "
            "without requiring DLQ reprocessing."
        ),
    ),

    "control_plane": ServiceSLO(
        service="control_plane",
        availability_target_pct=99.95,
        window_days=30,
        p95_latency_ms=200,
        p99_latency_ms=500,
        error_budget_minutes_per_month=_budget_minutes(99.95),
        team_owner="platform",
        severity_on_breach="SEV-1",
        description=(
            "Governance engine: policy enforcement, tenant provisioning, "
            "quota decisions. Control plane failure means no new requests "
            "can be admitted. Measured via heartbeat availability."
        ),
    ),

    "auth": ServiceSLO(
        service="auth",
        availability_target_pct=99.99,
        window_days=30,
        p95_latency_ms=100,
        p99_latency_ms=250,
        error_budget_minutes_per_month=_budget_minutes(99.99),
        team_owner="security",
        severity_on_breach="SEV-1",
        description=(
            "Authentication and JWT validation. Auth unavailability blocks "
            "all user-facing operations. Measured as fraction of valid auth "
            "requests returning in under p95 threshold."
        ),
    ),

    "semantic_cache": ServiceSLO(
        service="semantic_cache",
        availability_target_pct=99.50,
        window_days=30,
        p95_latency_ms=50,
        p99_latency_ms=100,
        error_budget_minutes_per_month=_budget_minutes(99.50),
        team_owner="platform",
        severity_on_breach="SEV-3",
        description=(
            "Semantic similarity cache for LLM response reuse. Cache misses "
            "are not errors — the system falls back to LLM. Measured as "
            "fraction of cache lookups completing within p95 threshold."
        ),
    ),

    "api": ServiceSLO(
        service="api",
        availability_target_pct=99.90,
        window_days=30,
        p95_latency_ms=3000,
        p99_latency_ms=5000,
        error_budget_minutes_per_month=_budget_minutes(99.90),
        team_owner="platform",
        severity_on_breach="SEV-2",
        description=(
            "External-facing REST API availability. Measured as HTTP 2xx + 3xx "
            "responses as fraction of total non-healthcheck requests."
        ),
    ),
}


def get_slo_for_service(service: str) -> Optional[ServiceSLO]:
    """Return the SLO definition for a named service, or None if not found."""
    return SLO_CATALOG.get(service)


def get_all_services() -> list[str]:
    """Return sorted list of all services with defined SLOs."""
    return sorted(SLO_CATALOG.keys())


def generate_slo_table_markdown() -> str:
    """Generate a markdown table of the SLO catalog for documentation."""
    lines = [
        "| Service | SLO Target | Budget (min/month) | p95 Latency | Owner | Breach SEV |",
        "|---------|-----------|-------------------|-------------|-------|-----------|",
    ]
    for svc in get_all_services():
        s = SLO_CATALOG[svc]
        p95 = f"{s.p95_latency_ms}ms" if s.p95_latency_ms else "N/A"
        lines.append(
            f"| {svc} | {s.availability_target_pct}% "
            f"| {s.error_budget_minutes_per_month:.1f} min "
            f"| {p95} | {s.team_owner} | {s.severity_on_breach} |"
        )
    return "\n".join(lines)
