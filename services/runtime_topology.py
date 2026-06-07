"""Runtime topology and startup policy for the platform.

This module centralizes the service ownership model used by the monolith,
deployment manifests, and test bootstrap policy.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
import os
from typing import Iterable


@dataclass(frozen=True)
class ServiceBoundary:
    name: str
    responsibility: str
    owned_paths: tuple[str, ...]
    queue_lanes: tuple[str, ...]
    scaling_mode: str
    async_boundary: str

    def to_dict(self) -> dict:
        return asdict(self)


SERVICE_BOUNDARIES: tuple[ServiceBoundary, ...] = (
    ServiceBoundary(
        name="auth-service",
        responsibility="Identity, JWT/JWKS validation, session bootstrap, and policy enforcement",
        owned_paths=("/api/auth", "/api/users", "/api/jwks", "/.well-known/jwks.json"),
        queue_lanes=("auth-events",),
        scaling_mode="request-driven",
        async_boundary="edge auth; no shared mutable state",
    ),
    ServiceBoundary(
        name="governance-service",
        responsibility="Policy evaluation, admission control, drift detection, compliance, and audit writes",
        owned_paths=("/api/governance", "/api/audit", "/api/observability"),
        queue_lanes=("audit-ledger", "policy-events"),
        scaling_mode="steady",
        async_boundary="policy decisions remain synchronous; writes are event-driven",
    ),
    ServiceBoundary(
        name="billing-service",
        responsibility="Plans, wallet, invoices, cost ledger, payment orchestration, and revenue controls",
        owned_paths=("/api/billing", "/api/payments"),
        queue_lanes=("billing-ledger", "billing-outbox"),
        scaling_mode="spiky",
        async_boundary="request admission is sync; settlement and reconciliation are async",
    ),
    ServiceBoundary(
        name="analytics-service",
        responsibility="Prompt analytics, reporting, aggregates, and cache-backed read models",
        owned_paths=("/api/analytics", "/metrics", "/api/observability/metrics"),
        queue_lanes=("analytics-read-model", "metrics-rollups"),
        scaling_mode="read-heavy",
        async_boundary="reads are served from cache; recompute happens out of band",
    ),
    ServiceBoundary(
        name="inference-router",
        responsibility="Model selection, provider routing, budgets, backpressure, and failover",
        owned_paths=("/v2/jobs/analyze", "/api/prompt-intel", "/api/prompt-router"),
        queue_lanes=("inference-fast", "inference-heavy", "provider-admission"),
        scaling_mode="latency-bound",
        async_boundary="routing decisions are synchronous; execution is queued or streamed",
    ),
    ServiceBoundary(
        name="websocket-gateway",
        responsibility="Realtime event fan-out, socket auth, and subscription bridging",
        owned_paths=("/ws/events",),
        queue_lanes=("ws-fanout", "pubsub-events"),
        scaling_mode="connection-bound",
        async_boundary="stateless gateway; all persistence lives in downstream services",
    ),
)


def should_skip_heavy_startup() -> bool:
    """Return True when startup should avoid non-essential background loops."""

    explicit = os.getenv("SKIP_HEAVY_STARTUP")
    if explicit is not None:
        return explicit.strip().lower() in {"1", "true", "yes", "on"}

    if any(os.getenv(name) for name in ("PYTEST_CURRENT_TEST", "TESTING", "CI")):
        return True

    db_url = os.getenv("DATABASE_URL", "")
    return isinstance(db_url, str) and db_url.startswith("sqlite")


def service_boundary_map() -> dict[str, dict]:
    return {boundary.name: boundary.to_dict() for boundary in SERVICE_BOUNDARIES}


def queue_lanes() -> tuple[str, ...]:
    lanes: list[str] = []
    for boundary in SERVICE_BOUNDARIES:
        lanes.extend(boundary.queue_lanes)
    return tuple(dict.fromkeys(lanes))
