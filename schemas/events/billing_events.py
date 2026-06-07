"""
WebSocket Event Schemas — Canonical Contract

All billing/wallet/session events follow this schema.
Events are:
  - Versioned (event_version field)
  - Idempotency-keyed (event_id = UUID4)
  - Replay-safe (sequence_number per user, monotonically increasing)
  - Ordered by sequence_number for client-side state reconciliation

Consumer contract:
  - On reconnect: request events since last_seen_sequence
  - Duplicate event_id → discard silently
  - sequence_number gap → request missed events or full refresh

Event types:
  wallet.updated          — balance changed (credit/debit/reservation)
  wallet.low_balance      — available balance below threshold
  wallet.depleted         — available balance reached zero
  usage.threshold_reached — energy usage crossed a % boundary
  billing.updated         — subscription changed, payment processed
  session.revoked         — this or all sessions revoked
  org.updated             — org membership or plan changed
  entitlement.changed     — plan mode access changed
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional, Literal


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_event_id() -> str:
    return str(uuid.uuid4())


# ── Wallet Events ──────────────────────────────────────────────────────────

@dataclass
class WalletUpdatedEvent:
    """
    Emitted on every balance mutation.
    Clients must apply events in sequence_number order.
    duplicate event_id → discard.
    """
    type: str = "wallet.updated"
    event_version: int = 1

    # Identity
    user_id: str = ""
    org_id: Optional[int] = None

    # Wallet state snapshot AFTER the mutation
    wallet_version: int = 0
    cached_balance: str = "0"           # Decimal as string to avoid float issues
    reserved_balance: str = "0"
    available_balance: str = "0"

    # Delta for this event
    delta: str = "0"                    # positive=credit, negative=debit
    reason: str = ""                    # "subscription_topup" | "inference_charge" | etc.
    related_request_id: Optional[str] = None

    # Ordering / dedup
    event_id: str = field(default_factory=_new_event_id)
    sequence_number: int = 0
    timestamp: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class WalletLowBalanceEvent:
    """Emitted when available_balance drops below user's threshold."""
    type: str = "wallet.low_balance"
    event_version: int = 1

    user_id: str = ""
    available_balance: str = "0"
    threshold: str = "0"               # The threshold that was crossed
    threshold_pct: int = 20            # % of plan allocation

    # Refill suggestions
    suggested_topup_plan: str = "topup_standard"
    suggested_topup_energy: int = 2000
    suggested_topup_price_inr: str = "249"

    event_id: str = field(default_factory=_new_event_id)
    timestamp: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class WalletDepletedEvent:
    """Emitted when available_balance reaches zero — hard block."""
    type: str = "wallet.depleted"
    event_version: int = 1

    user_id: str = ""
    plan_code: str = ""
    block_reason: str = "no_balance"

    event_id: str = field(default_factory=_new_event_id)
    timestamp: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict:
        return asdict(self)


# ── Usage Events ───────────────────────────────────────────────────────────

@dataclass
class UsageThresholdEvent:
    """Emitted when energy usage crosses 25%, 50%, 75%, 90%, 100% of allocation."""
    type: str = "usage.threshold_reached"
    event_version: int = 1

    user_id: str = ""
    threshold_pct: int = 0             # 25 | 50 | 75 | 90 | 100
    energy_used: int = 0
    energy_allocated: int = 0
    period_end: str = ""               # ISO datetime of current billing period end

    event_id: str = field(default_factory=_new_event_id)
    timestamp: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict:
        return asdict(self)


# ── Billing Events ─────────────────────────────────────────────────────────

@dataclass
class BillingUpdatedEvent:
    """Emitted on subscription changes, renewals, payment confirmations."""
    type: str = "billing.updated"
    event_version: int = 1

    user_id: str = ""
    org_id: Optional[int] = None

    update_kind: str = ""              # "subscription_activated" | "subscription_cancelled" |
                                       # "payment_succeeded" | "payment_failed" | "plan_upgraded" |
                                       # "plan_downgraded" | "topup_credited"

    plan_code: str = ""
    previous_plan_code: Optional[str] = None
    energy_credited: int = 0
    payment_amount_inr: Optional[str] = None
    invoice_number: Optional[str] = None
    next_renewal_date: Optional[str] = None

    event_id: str = field(default_factory=_new_event_id)
    timestamp: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict:
        return asdict(self)


# ── Session Events ─────────────────────────────────────────────────────────

@dataclass
class SessionRevokedEvent:
    """Emitted when a session is revoked. Client must logout immediately."""
    type: str = "session.revoked"
    event_version: int = 1

    user_id: str = ""
    session_id: str = ""               # "*" means all sessions
    reason: str = ""                   # "user_logout" | "admin_revoke" | "suspicious_activity" | etc.
    revoke_all: bool = False

    event_id: str = field(default_factory=_new_event_id)
    timestamp: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict:
        return asdict(self)


# ── Org Events ─────────────────────────────────────────────────────────────

@dataclass
class OrgUpdatedEvent:
    """Emitted on org membership or billing changes."""
    type: str = "org.updated"
    event_version: int = 1

    org_id: int = 0
    update_kind: str = ""              # "member_added" | "member_removed" | "role_changed" |
                                       # "plan_changed" | "seat_limit_reached"
    affected_user_id: Optional[str] = None
    new_role: Optional[str] = None
    new_plan: Optional[str] = None
    seat_count: Optional[int] = None

    event_id: str = field(default_factory=_new_event_id)
    timestamp: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict:
        return asdict(self)


# ── Entitlement Events ─────────────────────────────────────────────────────

@dataclass
class EntitlementChangedEvent:
    """Emitted when plan mode access changes (upgrade/downgrade/plan-change)."""
    type: str = "entitlement.changed"
    event_version: int = 1

    user_id: str = ""
    plan_code: str = ""
    allowed_modes: list = field(default_factory=list)  # ["fast", "balanced", "deep"]
    rate_limit_rpm: int = 0
    context_window_k: int = 0
    max_concurrent: int = 1

    event_id: str = field(default_factory=_new_event_id)
    timestamp: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


# ── Event Registry ─────────────────────────────────────────────────────────

EVENT_TYPES = {
    "wallet.updated":          WalletUpdatedEvent,
    "wallet.low_balance":      WalletLowBalanceEvent,
    "wallet.depleted":         WalletDepletedEvent,
    "usage.threshold_reached": UsageThresholdEvent,
    "billing.updated":         BillingUpdatedEvent,
    "session.revoked":         SessionRevokedEvent,
    "org.updated":             OrgUpdatedEvent,
    "entitlement.changed":     EntitlementChangedEvent,
}
