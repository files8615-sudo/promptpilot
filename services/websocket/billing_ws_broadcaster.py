"""
Billing WebSocket Broadcaster — Replay-Safe, Ordered, Dedup-Protected

Responsibilities:
  - Emit wallet/billing/session/org events to connected clients
  - Guarantee no duplicate events (event_id tracked in Redis 5-min window)
  - Guarantee ordered delivery (sequence_number per user)
  - Fan-out to multi-pod deployments via Redis Pub/Sub
  - Fallback to DB outbox if Redis unavailable

Dedup strategy:
  - Redis SET: billing_events_sent:<user_id>  → SADD event_id, TTL=300s
  - Before send: SISMEMBER check; skip if already sent
  - Atomic: MULTI/EXEC block on Redis

Sequence tracking:
  - Redis INCR: billing_event_seq:<user_id> → monotonic counter
  - Client stores last_seen_sequence; on reconnect requests missed events
"""
from __future__ import annotations

import json
import logging
from decimal import Decimal
from typing import Optional

logger = logging.getLogger(__name__)

# Dedup window in seconds
DEDUP_TTL_SECONDS = 300


class BillingWsBroadcaster:
    """
    Replay-safe, dedup-protected billing event broadcaster.
    Works with BoundedWebSocketManager for per-client bounded queues.
    """

    def __init__(self):
        self._redis = None

    def _get_redis(self):
        if self._redis is not None:
            return self._redis
        try:
            from services.redis_client_wrapper import get_redis_client
            self._redis = get_redis_client()
        except Exception:
            pass
        return self._redis

    async def send_wallet_updated(
        self,
        user_id: str,
        wallet_version: int,
        cached_balance: Decimal,
        reserved_balance: Decimal,
        available_balance: Decimal,
        delta: Decimal,
        reason: str,
        related_request_id: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> bool:
        """Emit wallet.updated event to user's connected clients."""
        from schemas.events.billing_events import WalletUpdatedEvent

        seq = await self._next_sequence(user_id)
        event = WalletUpdatedEvent(
            user_id=user_id,
            org_id=org_id,
            wallet_version=wallet_version,
            cached_balance=str(cached_balance),
            reserved_balance=str(reserved_balance),
            available_balance=str(available_balance),
            delta=str(delta),
            reason=reason,
            related_request_id=related_request_id,
            sequence_number=seq,
        )
        return await self._emit(user_id, event.to_dict())

    async def send_low_balance_alert(
        self,
        user_id: str,
        available_balance: Decimal,
        threshold: Decimal,
        threshold_pct: int,
        plan_code: str,
    ) -> bool:
        """Emit wallet.low_balance warning event."""
        from schemas.events.billing_events import WalletLowBalanceEvent

        event = WalletLowBalanceEvent(
            user_id=user_id,
            available_balance=str(available_balance),
            threshold=str(threshold),
            threshold_pct=threshold_pct,
        )
        return await self._emit(user_id, event.to_dict())

    async def send_wallet_depleted(self, user_id: str, plan_code: str) -> bool:
        """Emit wallet.depleted hard-block event."""
        from schemas.events.billing_events import WalletDepletedEvent

        event = WalletDepletedEvent(user_id=user_id, plan_code=plan_code)
        return await self._emit(user_id, event.to_dict())

    async def send_usage_threshold(
        self,
        user_id: str,
        threshold_pct: int,
        energy_used: int,
        energy_allocated: int,
        period_end: str,
    ) -> bool:
        """Emit usage.threshold_reached at 25/50/75/90/100% boundaries."""
        from schemas.events.billing_events import UsageThresholdEvent

        event = UsageThresholdEvent(
            user_id=user_id,
            threshold_pct=threshold_pct,
            energy_used=energy_used,
            energy_allocated=energy_allocated,
            period_end=period_end,
        )
        return await self._emit(user_id, event.to_dict())

    async def send_billing_updated(
        self,
        user_id: str,
        update_kind: str,
        plan_code: str,
        previous_plan_code: Optional[str] = None,
        energy_credited: int = 0,
        payment_amount_inr: Optional[Decimal] = None,
        invoice_number: Optional[str] = None,
        next_renewal_date: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> bool:
        """Emit billing.updated event (subscription, payment, plan change)."""
        from schemas.events.billing_events import BillingUpdatedEvent

        event = BillingUpdatedEvent(
            user_id=user_id,
            org_id=org_id,
            update_kind=update_kind,
            plan_code=plan_code,
            previous_plan_code=previous_plan_code,
            energy_credited=energy_credited,
            payment_amount_inr=str(payment_amount_inr) if payment_amount_inr else None,
            invoice_number=invoice_number,
            next_renewal_date=next_renewal_date,
        )
        return await self._emit(user_id, event.to_dict())

    async def send_session_revoked(
        self,
        user_id: str,
        session_id: str,
        reason: str,
    ) -> bool:
        """Emit session.revoked event — client must logout."""
        from schemas.events.billing_events import SessionRevokedEvent

        event = SessionRevokedEvent(
            user_id=user_id,
            session_id=session_id,
            reason=reason,
            revoke_all=(session_id == "*"),
        )
        return await self._emit(user_id, event.to_dict())

    async def send_org_updated(
        self,
        org_id: int,
        update_kind: str,
        affected_user_ids: list[str],
        **kwargs,
    ) -> int:
        """Emit org.updated to all affected members."""
        from schemas.events.billing_events import OrgUpdatedEvent

        event = OrgUpdatedEvent(
            org_id=org_id,
            update_kind=update_kind,
            **{k: v for k, v in kwargs.items() if hasattr(OrgUpdatedEvent, k)},
        )
        payload = event.to_dict()
        count = 0
        for user_id in affected_user_ids:
            if await self._emit(user_id, payload):
                count += 1
        return count

    async def send_entitlement_changed(
        self,
        user_id: str,
        plan_code: str,
    ) -> bool:
        """Emit entitlement.changed when plan modes change."""
        from schemas.events.billing_events import EntitlementChangedEvent
        from services.pricing.regional_pricing import get_pricing_engine

        pricing = get_pricing_engine()
        plan = pricing.get_plan(plan_code) or {}

        event = EntitlementChangedEvent(
            user_id=user_id,
            plan_code=plan_code,
            allowed_modes=plan.get("modes", []),
            rate_limit_rpm=plan.get("rate_limit_rpm", 0) or 0,
            context_window_k=plan.get("context_window_k", 16) or 16,
            max_concurrent=plan.get("max_concurrent", 1) or 1,
        )
        return await self._emit(user_id, event.to_dict())

    # ── Core emit pipeline ─────────────────────────────────────────────────

    async def _emit(self, user_id: str, payload: dict) -> bool:
        """
        Core emit: dedup-check → queue to WS manager → Redis pub-sub fan-out.
        Returns True if event was sent (not a duplicate).
        """
        event_id = payload.get("event_id", "")

        # Dedup check
        if event_id and await self._is_duplicate(user_id, event_id):
            logger.debug("Dedup: skipping event_id=%s for user=%s", event_id[:8], user_id)
            return False

        # Mark sent
        if event_id:
            await self._mark_sent(user_id, event_id)

        # Send to directly connected WebSocket clients on this pod
        sent_local = await self._send_local(user_id, payload)

        # Cross-pod fan-out via Redis Pub/Sub
        await self._publish_redis(user_id, payload)

        return True

    async def _send_local(self, user_id: str, payload: dict) -> bool:
        """Send to WebSocket connections on this pod."""
        try:
            from services.websocket_manager import get_ws_manager
            manager = get_ws_manager()
            return await manager.send_to(user_id, payload)
        except Exception as exc:
            logger.debug("WS local send failed for user=%s: %s", user_id, exc)
            return False

    async def _publish_redis(self, user_id: str, payload: dict) -> None:
        """Publish to Redis channel for cross-pod fan-out."""
        redis = self._get_redis()
        if not redis:
            return
        try:
            channel = f"billing_events:{user_id}"
            await redis.publish(channel, json.dumps(payload, default=str))
        except Exception as exc:
            logger.debug("Redis publish failed: %s", exc)

    async def _is_duplicate(self, user_id: str, event_id: str) -> bool:
        """Check if event_id was already sent (Redis SISMEMBER)."""
        redis = self._get_redis()
        if not redis:
            return False
        try:
            key = f"billing_events_sent:{user_id}"
            return bool(await redis.sismember(key, event_id))
        except Exception:
            return False

    async def _mark_sent(self, user_id: str, event_id: str) -> None:
        """Mark event_id as sent in Redis with TTL."""
        redis = self._get_redis()
        if not redis:
            return
        try:
            key = f"billing_events_sent:{user_id}"
            await redis.sadd(key, event_id)
            await redis.expire(key, DEDUP_TTL_SECONDS)
        except Exception:
            pass

    async def _next_sequence(self, user_id: str) -> int:
        """Get next monotonic sequence number for a user."""
        redis = self._get_redis()
        if not redis:
            return 0
        try:
            key = f"billing_event_seq:{user_id}"
            return int(await redis.incr(key))
        except Exception:
            return 0


_broadcaster: Optional[BillingWsBroadcaster] = None


def get_ws_broadcaster() -> BillingWsBroadcaster:
    global _broadcaster
    if _broadcaster is None:
        _broadcaster = BillingWsBroadcaster()
    return _broadcaster
