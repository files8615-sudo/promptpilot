"""
Billing Event Bus — Component 6 (Phase 3)

Redis Streams-based durable event pipeline replacing in-process asyncio.Queue.

Streams:
    billing:usage_events    — raw inference completions
    billing:ledger_writes   — financial + energy ledger entries
    billing:notifications   — user-facing balance alerts (→ WebSocket)

Consumer Groups:
    billing_worker          — usage → ledger + wallet update
    notification_worker     — balance alerts → WebSocket push
    analytics_worker        — feeds profit margin dashboard

Why Redis Streams instead of asyncio.Queue?
    - Survives server restart (events persist in Redis)
    - Multi-consumer fan-out (billing + analytics simultaneously)
    - Built-in replay via XRANGE for debugging
    - Backpressure via MAXLEN trimming
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any, Optional

logger = logging.getLogger(__name__)

STREAM_BILLING       = "queue:billing"
STREAM_ANALYTICS     = "queue:analytics"
STREAM_OBSERVABILITY = "queue:observability"
STREAM_NOTIFY        = "queue:notifications"
STREAM_ASYNC_OPT     = "queue:async_optimization"
STREAM_LEDGER        = "billing:ledger_writes"
STREAM_USAGE         = "billing:usage_events" # Keep as fallback key name
STREAM_MAXLEN        = int(os.getenv("BILLING_STREAM_MAXLEN", "10000"))


# ── Event payloads ────────────────────────────────────────────────────────

@dataclass
class UsageCompletedEvent:
    request_id: str
    user_id: str
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    estimated_cost_usd: str     # Decimal serialised as str
    energy_points_used: str
    route_tier: str
    cache_layer_hit: Optional[str]
    latency_ms: int
    reservation_id: Optional[int]
    client_request_id: Optional[str]
    org_id: Optional[int] = None
    risk_score: Optional[int] = None
    # v3.0 Event-based usage ledger additions
    tokens_in: Optional[int] = None
    tokens_out: Optional[int] = None
    cache_hit: Optional[bool] = None
    fallback_used: Optional[bool] = None
    credits_charged: Optional[float] = None


@dataclass
class LedgerWriteEvent:
    event_type: str             # "credit" | "debit"
    user_id: str
    delta_points: str           # Decimal as str
    reason: str
    idempotency_key: str
    related_request_id: Optional[str] = None
    related_financial_id: Optional[int] = None
    reservation_id: Optional[int] = None
    org_id: Optional[int] = None


@dataclass
class WalletNotificationEvent:
    user_id: str
    new_balance: str            # Decimal as str
    delta: str
    reason: str
    timestamp: float = 0.0


class BillingEventBus:
    """
    Thin wrapper around Redis Streams for billing events.

    Usage:
        bus = await BillingEventBus.create(redis_client)
        await bus.publish_usage_completed(event)
    """

    def __init__(self, redis):
        self._redis = redis

    @classmethod
    async def create(cls, redis) -> "BillingEventBus":
        """Create consumer groups if they don't exist."""
        bus = cls(redis)
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if wrapper.health.is_available:
            await bus._ensure_groups()
        else:
            logger.warning("BillingEventBus: Redis is not available, skipping consumer group creation")
        return bus

    async def publish_usage_completed(self, event: UsageCompletedEvent) -> str:
        """Publish a completed inference event to isolated streams."""
        # Auto-populate for event compatibility
        if event.tokens_in is None:
            event.tokens_in = event.input_tokens
        if event.tokens_out is None:
            event.tokens_out = event.output_tokens
        if event.cache_hit is None:
            event.cache_hit = bool(event.cache_layer_hit)
        if event.fallback_used is None:
            event.fallback_used = False
        if event.credits_charged is None:
            try:
                event.credits_charged = float(event.energy_points_used or 0.0)
            except Exception:
                event.credits_charged = 0.0

        data = asdict(event)
        
        # Isolated streams fan-out
        billing_id = await self._publish(STREAM_BILLING, data)
        await self._publish(STREAM_ANALYTICS, data)
        await self._publish(STREAM_OBSERVABILITY, data)
        
        # Async optimization stream
        if event.route_tier == "high" or event.cached_tokens > 0:
            await self._publish(STREAM_ASYNC_OPT, data)
            
        return billing_id

    async def publish_ledger_write(self, event: LedgerWriteEvent) -> str:
        """Publish a ledger write instruction."""
        return await self._publish(STREAM_LEDGER, asdict(event))

    async def publish_wallet_notification(self, event: WalletNotificationEvent) -> str:
        """Publish a user-facing wallet balance update."""
        if event.timestamp == 0.0:
            event.timestamp = time.time()
        return await self._publish(STREAM_NOTIFY, asdict(event))

    async def read_usage_events(self, group: str, consumer: str,
                                count: int = 10, block_ms: int = 1000):
        """Read pending usage events for a consumer group from isolated queues."""
        if group == "analytics_worker":
            return await self._read(STREAM_ANALYTICS, group, consumer, count, block_ms)
        elif group == "observability_worker":
            return await self._read(STREAM_OBSERVABILITY, group, consumer, count, block_ms)
        elif group == "async_opt_worker":
            return await self._read(STREAM_ASYNC_OPT, group, consumer, count, block_ms)
        else:
            return await self._read(STREAM_BILLING, group, consumer, count, block_ms)

    async def read_ledger_events(self, group: str, consumer: str,
                                 count: int = 10, block_ms: int = 1000):
        return await self._read(STREAM_LEDGER, group, consumer, count, block_ms)

    async def read_notification_events(self, group: str, consumer: str,
                                       count: int = 10, block_ms: int = 1000):
        return await self._read(STREAM_NOTIFY, group, consumer, count, block_ms)

    async def ack(self, stream: str, group: str, message_id: str) -> None:
        """Acknowledge a processed message."""
        actual_stream = stream
        if stream == "billing:usage_events":
            if group == "analytics_worker":
                actual_stream = STREAM_ANALYTICS
            elif group == "observability_worker":
                actual_stream = STREAM_OBSERVABILITY
            elif group == "async_opt_worker":
                actual_stream = STREAM_ASYNC_OPT
            else:
                actual_stream = STREAM_BILLING
        await self._redis.xack(actual_stream, group, message_id)

    async def get_stream_info(self) -> dict[str, Any]:
        """Return stream lengths for observability."""
        info = {}
        for stream in (STREAM_BILLING, STREAM_ANALYTICS, STREAM_OBSERVABILITY, STREAM_LEDGER, STREAM_NOTIFY, STREAM_ASYNC_OPT):
            try:
                length = await self._redis.xlen(stream)
                info[stream] = {"length": length}
            except Exception:
                info[stream] = {"error": "unavailable"}
        return info

    # ── Private ──────────────────────────────────────────────────────────

    async def _publish(self, stream: str, data: dict) -> str:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if not wrapper.health.is_available:
            logger.debug("BillingEventBus: skipping publish to %s, Redis is unavailable", stream)
            return "mock-msg-id"
        
        flat = {k: str(v) if v is not None else "" for k, v in data.items()}
        msg_id = await wrapper.execute(
            lambda r, s=stream, f=flat: r.xadd(s, f, maxlen=STREAM_MAXLEN, approximate=True),
            fallback_value="mock-msg-id",
            timeout=0.2,
            label=f"xadd_{stream}"
        )
        logger.debug("BillingEventBus: published to %s id=%s", stream, msg_id)
        return msg_id

    async def _read(self, stream: str, group: str, consumer: str,
                    count: int, block_ms: int):
        try:
            messages = await self._redis.xreadgroup(
                group, consumer, {stream: ">"}, count=count, block=block_ms
            )
            return messages
        except Exception as exc:
            logger.warning("BillingEventBus: read error stream=%s: %s", stream, exc)
            return []

    async def _ensure_groups(self) -> None:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if not wrapper.health.is_available:
            logger.warning("BillingEventBus: skipping group creation, Redis is unavailable")
            return

        groups = [
            (STREAM_BILLING, "billing_worker"),
            (STREAM_ANALYTICS, "analytics_worker"),
            (STREAM_OBSERVABILITY, "observability_worker"),
            (STREAM_ASYNC_OPT, "async_opt_worker"),
            (STREAM_LEDGER, "billing_worker"),
            (STREAM_NOTIFY, "notification_worker"),
        ]
        for stream, group in groups:
            if not wrapper.health.is_available:
                logger.warning("BillingEventBus: skipping group creation for %s/%s, Redis marked unavailable", stream, group)
                break
            
            async def run_create(r, s=stream, g=group):
                try:
                    await r.xgroup_create(s, g, id="$", mkstream=True)
                except Exception as exc:
                    if "BUSYGROUP" not in str(exc):
                        raise
            
            try:
                await wrapper.execute(
                    run_create,
                    timeout=0.2,
                    label=f"xgroup_create_{stream}_{group}"
                )
                logger.info("BillingEventBus: ensured consumer group %s on %s", group, stream)
            except Exception as exc:
                logger.warning("BillingEventBus: group create error %s/%s: %s", stream, group, exc)


# ── Singleton ──────────────────────────────────────────────────────────────

_bus: Optional[BillingEventBus] = None

async def get_billing_event_bus(redis) -> BillingEventBus:
    global _bus
    if _bus is None:
        _bus = await BillingEventBus.create(redis)
    return _bus
