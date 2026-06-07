"""
Usage Metering Service — Component 1C

Records raw inference telemetry. NOT used for billing decisions.
Used for: analytics, margin reporting, token velocity, chargeback defense.

Separated from EnergyLedger so financial queries stay clean.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


@dataclass
class UsageEventData:
    """Input DTO for recording a completed inference event."""
    request_id: str                        # unique per LLM call — idempotency key
    user_id: str
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: Decimal
    # Optional enrichment
    org_id: Optional[int] = None
    cached_tokens: int = 0
    route_tier: Optional[str] = None       # cheap | mid | high
    route_strategy: Optional[str] = None   # routing reason string
    cache_layer_hit: Optional[str] = None  # exact | semantic | org | context | tool
    energy_points_used: Optional[Decimal] = None
    latency_ms: Optional[int] = None
    ttfb_ms: Optional[int] = None
    stream_complete: bool = True
    risk_score: Optional[int] = None


@dataclass
class UsageEventResult:
    id: int
    request_id: str
    was_duplicate: bool = False


@dataclass
class UsageSummary:
    total_requests: int
    total_input_tokens: int
    total_output_tokens: int
    total_cached_tokens: int
    total_cost_usd: Decimal
    total_energy_points: Decimal
    avg_latency_ms: Optional[float]
    cache_hit_rate: float              # fraction 0.0–1.0


class UsageMeteringService:
    """
    Records and queries usage_events table.
    All writes are idempotent via UniqueConstraint("request_id").
    """

    async def record(self, db: AsyncSession, event: UsageEventData) -> UsageEventResult:
        """
        Insert a usage event row. Duplicate request_id is a no-op.
        Returns UsageEventResult with was_duplicate=True on replay.
        """
        from database.models import UsageEvent

        total_tokens = event.input_tokens + event.output_tokens

        stmt = (
            pg_insert(UsageEvent)
            .values(
                request_id=event.request_id,
                user_id=event.user_id,
                org_id=event.org_id,
                model=event.model,
                provider=event.provider,
                route_tier=event.route_tier,
                route_strategy=event.route_strategy,
                cache_layer_hit=event.cache_layer_hit,
                input_tokens=event.input_tokens,
                output_tokens=event.output_tokens,
                cached_tokens=event.cached_tokens,
                total_tokens=total_tokens,
                estimated_cost_usd=event.estimated_cost_usd,
                energy_points_used=event.energy_points_used,
                latency_ms=event.latency_ms,
                ttfb_ms=event.ttfb_ms,
                stream_complete=event.stream_complete,
                risk_score=event.risk_score,
            )
            .on_conflict_do_nothing(constraint="uq_usage_event_request")
            .returning(UsageEvent.id)
        )

        result = await db.execute(stmt)
        inserted_id = result.scalar_one_or_none()

        if inserted_id is not None:
            logger.debug("UsageMetering: recorded request_id=%s model=%s tokens=%d cost=$%s",
                         event.request_id, event.model, total_tokens, event.estimated_cost_usd)
            return UsageEventResult(id=inserted_id, request_id=event.request_id, was_duplicate=False)

        # Duplicate
        existing = await db.execute(
            select(UsageEvent).where(UsageEvent.request_id == event.request_id)
        )
        row = existing.scalar_one()
        return UsageEventResult(id=row.id, request_id=event.request_id, was_duplicate=True)

    async def get_summary(self, db: AsyncSession, user_id: str, start, end) -> UsageSummary:
        """Aggregate usage stats for a user in a time window."""
        from database.models import UsageEvent

        q = select(
            func.count().label("total_requests"),
            func.sum(UsageEvent.input_tokens).label("total_input"),
            func.sum(UsageEvent.output_tokens).label("total_output"),
            func.sum(UsageEvent.cached_tokens).label("total_cached"),
            func.sum(UsageEvent.estimated_cost_usd).label("total_cost"),
            func.sum(UsageEvent.energy_points_used).label("total_energy"),
            func.avg(UsageEvent.latency_ms).label("avg_latency"),
            func.count(UsageEvent.cache_layer_hit).label("cache_hits"),
        ).where(
            UsageEvent.user_id == user_id,
            UsageEvent.created_at.between(start, end),
        )

        row = (await db.execute(q)).one()
        total = row.total_requests or 0
        cache_hits = row.cache_hits or 0

        return UsageSummary(
            total_requests=total,
            total_input_tokens=int(row.total_input or 0),
            total_output_tokens=int(row.total_output or 0),
            total_cached_tokens=int(row.total_cached or 0),
            total_cost_usd=Decimal(str(row.total_cost or 0)),
            total_energy_points=Decimal(str(row.total_energy or 0)),
            avg_latency_ms=float(row.avg_latency) if row.avg_latency else None,
            cache_hit_rate=cache_hits / total if total > 0 else 0.0,
        )

    async def get_model_breakdown(self, db: AsyncSession, user_id: str, start, end) -> list[dict]:
        """Cost and usage broken down by model+provider."""
        from database.models import UsageEvent

        q = select(
            UsageEvent.model,
            UsageEvent.provider,
            UsageEvent.route_tier,
            func.count().label("requests"),
            func.sum(UsageEvent.total_tokens).label("tokens"),
            func.sum(UsageEvent.estimated_cost_usd).label("cost_usd"),
        ).where(
            UsageEvent.user_id == user_id,
            UsageEvent.created_at.between(start, end),
        ).group_by(UsageEvent.model, UsageEvent.provider, UsageEvent.route_tier)

        rows = (await db.execute(q)).all()
        return [
            {
                "model": r.model, "provider": r.provider, "tier": r.route_tier,
                "requests": r.requests, "tokens": int(r.tokens or 0),
                "cost_usd": float(r.cost_usd or 0),
            }
            for r in rows
        ]


_service: Optional[UsageMeteringService] = None

def get_usage_metering() -> UsageMeteringService:
    global _service
    if _service is None:
        _service = UsageMeteringService()
    return _service
