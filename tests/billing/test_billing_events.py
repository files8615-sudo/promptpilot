"""
Tests — Billing Event Schemas

Covers:
  - All event types serialize to dicts with required fields
  - event_id is unique (UUID4)
  - sequence_number is included
  - Decimal values are string-serialized (no float precision loss)
  - Event registry contains all documented types
"""
import pytest
from decimal import Decimal
from datetime import datetime, timezone

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from schemas.events.billing_events import (
    WalletUpdatedEvent,
    WalletLowBalanceEvent,
    WalletDepletedEvent,
    UsageThresholdEvent,
    BillingUpdatedEvent,
    SessionRevokedEvent,
    OrgUpdatedEvent,
    EntitlementChangedEvent,
    EVENT_TYPES,
)


class TestWalletUpdatedEvent:
    def test_serializes_to_dict(self):
        evt = WalletUpdatedEvent(
            user_id="u123",
            wallet_version=5,
            cached_balance="1500",
            reserved_balance="100",
            available_balance="1400",
            delta="-50",
            reason="inference_charge",
            sequence_number=42,
        )
        d = evt.to_dict()
        assert d["type"] == "wallet.updated"
        assert d["user_id"] == "u123"
        assert d["cached_balance"] == "1500"
        assert d["delta"] == "-50"
        assert d["sequence_number"] == 42
        assert "event_id" in d
        assert len(d["event_id"]) > 0

    def test_event_id_is_unique(self):
        e1 = WalletUpdatedEvent()
        e2 = WalletUpdatedEvent()
        assert e1.event_id != e2.event_id

    def test_decimal_balance_serializes_as_string(self):
        evt = WalletUpdatedEvent(
            cached_balance=str(Decimal("1499.99")),
            delta=str(Decimal("-0.01")),
        )
        d = evt.to_dict()
        assert d["cached_balance"] == "1499.99"
        assert d["delta"] == "-0.01"


class TestBillingUpdatedEvent:
    def test_plan_upgrade_event(self):
        evt = BillingUpdatedEvent(
            user_id="u456",
            update_kind="plan_upgraded",
            plan_code="pro",
            previous_plan_code="starter",
            energy_credited=3500,
        )
        d = evt.to_dict()
        assert d["update_kind"] == "plan_upgraded"
        assert d["previous_plan_code"] == "starter"
        assert d["energy_credited"] == 3500

    def test_payment_succeeded_event(self):
        evt = BillingUpdatedEvent(
            user_id="u789",
            update_kind="payment_succeeded",
            plan_code="pro",
            payment_amount_inr="499.00",
            invoice_number="INV-2024-0001",
        )
        d = evt.to_dict()
        assert d["invoice_number"] == "INV-2024-0001"


class TestSessionRevokedEvent:
    def test_single_session_revoke(self):
        evt = SessionRevokedEvent(
            user_id="u1",
            session_id="sess_abc123",
            reason="user_logout",
            revoke_all=False,
        )
        d = evt.to_dict()
        assert d["revoke_all"] is False
        assert d["reason"] == "user_logout"

    def test_all_sessions_revoke(self):
        evt = SessionRevokedEvent(
            user_id="u1",
            session_id="*",
            reason="suspicious_activity",
            revoke_all=True,
        )
        d = evt.to_dict()
        assert d["revoke_all"] is True
        assert d["session_id"] == "*"


class TestUsageThresholdEvent:
    @pytest.mark.parametrize("threshold_pct", [25, 50, 75, 90, 100])
    def test_threshold_boundaries(self, threshold_pct):
        evt = UsageThresholdEvent(
            user_id="u1",
            threshold_pct=threshold_pct,
            energy_used=threshold_pct * 15,
            energy_allocated=1500,
            period_end="2024-02-01T00:00:00Z",
        )
        d = evt.to_dict()
        assert d["threshold_pct"] == threshold_pct
        assert d["type"] == "usage.threshold_reached"


class TestEntitlementChangedEvent:
    def test_pro_plan_entitlement(self):
        evt = EntitlementChangedEvent(
            user_id="u1",
            plan_code="pro",
            allowed_modes=["fast", "balanced"],
            rate_limit_rpm=60,
            context_window_k=64,
            max_concurrent=5,
        )
        d = evt.to_dict()
        assert "fast" in d["allowed_modes"]
        assert "balanced" in d["allowed_modes"]
        assert "deep" not in d["allowed_modes"]

    def test_starter_plan_entitlement(self):
        evt = EntitlementChangedEvent(
            user_id="u2",
            plan_code="starter",
            allowed_modes=["fast"],
            rate_limit_rpm=30,
            context_window_k=16,
            max_concurrent=2,
        )
        d = evt.to_dict()
        assert d["allowed_modes"] == ["fast"]


class TestEventRegistry:
    def test_all_event_types_registered(self):
        expected = {
            "wallet.updated",
            "wallet.low_balance",
            "wallet.depleted",
            "usage.threshold_reached",
            "billing.updated",
            "session.revoked",
            "org.updated",
            "entitlement.changed",
        }
        assert set(EVENT_TYPES.keys()) == expected

    def test_all_events_have_event_version(self):
        for event_type, cls in EVENT_TYPES.items():
            evt = cls()
            d = evt.to_dict()
            assert "event_version" in d, f"{event_type} missing event_version"
            assert d["event_version"] >= 1

    def test_all_events_have_timestamp(self):
        for event_type, cls in EVENT_TYPES.items():
            evt = cls()
            d = evt.to_dict()
            assert "timestamp" in d, f"{event_type} missing timestamp"
            # Validate ISO format
            ts = d["timestamp"]
            assert "T" in ts, f"{event_type} timestamp not ISO: {ts}"
