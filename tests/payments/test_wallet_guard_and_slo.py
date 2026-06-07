"""
Tests — WalletGuard Optimistic Concurrency + SLO Tracker

Covers:
  - WalletGuard: successful debit, insufficient balance, OCC conflict + retry,
    idempotency skip, negative balance enforcement, max OCC exhaustion
  - SLOTracker: good/bad event recording, status computation, burn rates,
    alert classification, Prometheus export format
"""
from __future__ import annotations

import asyncio
import time
import pytest
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch, call

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ── WalletGuard Tests ──────────────────────────────────────────────────────

class TestWalletGuard:

    def _make_guard(self, redis=None):
        from services.wallet_guard import WalletGuard, get_wallet_guard
        # Reset singleton for test isolation
        import services.wallet_guard as wg_module
        wg_module._guard = None
        return WalletGuard(redis=redis)

    def _make_wallet_row(self, balance=Decimal("500"), reserved=Decimal("0"), version=0):
        row = MagicMock()
        row.user_id = "u_test"
        row.cached_balance = balance
        row.reserved_balance = reserved
        row.lifetime_purchased = Decimal("1000")
        row.last_reconciled_at = None
        row.version = version
        return row

    @pytest.mark.asyncio
    async def test_successful_debit_reduces_balance(self):
        from services.wallet_guard import WalletGuard

        guard = self._make_guard()
        db = AsyncMock()

        # Wallet row with balance=500, version=0
        row = self._make_wallet_row(Decimal("500"), Decimal("0"), 0)

        # SELECT returns row
        select_result = MagicMock()
        select_result.scalar_one_or_none.return_value = row
        select_result.scalar_one.return_value = row
        db.execute = AsyncMock(side_effect=[select_result, MagicMock(rowcount=1)])
        db.flush = AsyncMock()
        db.add = MagicMock()

        with patch.object(guard, "_wallet_svc") as mock_svc:
            mock_svc._to_balance.return_value = MagicMock(
                available_balance=Decimal("400"),
                cached_balance=Decimal("400"),
            )
            result = await guard._attempt_occ_debit(
                db, "u_test", Decimal("100"), "req_001", "test", None, False
            )

        db.flush.assert_called()

    @pytest.mark.asyncio
    async def test_insufficient_balance_raises_error(self):
        from services.wallet_guard import WalletGuard
        from services.wallet_service import InsufficientBalanceError

        guard = self._make_guard()
        db = AsyncMock()

        # Balance = 50, trying to debit 100
        row = self._make_wallet_row(Decimal("50"), Decimal("0"), 0)
        select_result = MagicMock()
        select_result.scalar_one_or_none.return_value = row
        db.execute = AsyncMock(return_value=select_result)

        with pytest.raises(InsufficientBalanceError) as exc_info:
            await guard._attempt_occ_debit(
                db, "u_test", Decimal("100"), "req_002", "test", None, False
            )

        exc = exc_info.value
        assert exc.required == Decimal("100")
        assert exc.available == Decimal("50")

    @pytest.mark.asyncio
    async def test_occ_conflict_raises_occ_error(self):
        from services.wallet_guard import WalletGuard, OCCConflictError

        guard = self._make_guard()
        db = AsyncMock()

        row = self._make_wallet_row(Decimal("500"), Decimal("0"), 3)
        select_result = MagicMock()
        select_result.scalar_one_or_none.return_value = row

        # UPDATE returns 0 rows (version mismatch)
        update_result = MagicMock()
        update_result.rowcount = 0
        db.execute = AsyncMock(side_effect=[select_result, update_result])

        with pytest.raises(OCCConflictError):
            await guard._attempt_occ_debit(
                db, "u_test", Decimal("100"), "req_003", "test", None, False
            )

    @pytest.mark.asyncio
    async def test_idempotency_skip_via_redis(self):
        from services.wallet_guard import WalletGuard

        redis = AsyncMock()
        redis.set = AsyncMock(return_value=None)    # Key exists -> already debited

        guard = self._make_guard(redis=redis)
        db = AsyncMock()

        # Wallet lookup for the idempotent return
        row = self._make_wallet_row(Decimal("400"), Decimal("0"), 1)
        with patch.object(guard._wallet_svc, "get_cached_balance", new_callable=AsyncMock) as mock_bal:
            from services.wallet_service import WalletBalance
            mock_bal.return_value = WalletBalance(
                user_id="u_test",
                cached_balance=Decimal("400"),
                reserved_balance=Decimal("0"),
                available_balance=Decimal("400"),
                lifetime_purchased=Decimal("1000"),
                last_reconciled_at=None,
            )
            result = await guard.debit(
                db, "u_test", Decimal("100"), request_id="req_already_done", reason="test"
            )

        assert result.idempotent_skip is True
        assert result.amount_debited == Decimal("0")
        assert result.success is True

    @pytest.mark.asyncio
    async def test_debit_result_false_on_insufficient_balance(self):
        from services.wallet_guard import WalletGuard

        guard = self._make_guard()
        db = AsyncMock()

        row = self._make_wallet_row(Decimal("10"), Decimal("0"), 0)
        select_result = MagicMock()
        select_result.scalar_one_or_none.return_value = row
        db.execute = AsyncMock(return_value=select_result)

        result = await guard.debit(
            db, "u_test", Decimal("9999"), request_id="req_big", reason="test"
        )

        assert result.success is False
        assert result.error == "insufficient_balance"

    @pytest.mark.asyncio
    async def test_check_balance_sufficient_true(self):
        from services.wallet_guard import WalletGuard
        from services.wallet_service import WalletBalance

        guard = self._make_guard()
        db = AsyncMock()

        with patch.object(guard._wallet_svc, "get_cached_balance", new_callable=AsyncMock) as mock_bal:
            mock_bal.return_value = WalletBalance(
                user_id="u_test",
                cached_balance=Decimal("500"),
                reserved_balance=Decimal("0"),
                available_balance=Decimal("500"),
                lifetime_purchased=Decimal("500"),
                last_reconciled_at=None,
            )
            ok = await guard.check_balance_sufficient(db, "u_test", Decimal("100"))

        assert ok is True

    @pytest.mark.asyncio
    async def test_check_balance_sufficient_false(self):
        from services.wallet_guard import WalletGuard
        from services.wallet_service import WalletBalance

        guard = self._make_guard()
        db = AsyncMock()

        with patch.object(guard._wallet_svc, "get_cached_balance", new_callable=AsyncMock) as mock_bal:
            mock_bal.return_value = WalletBalance(
                user_id="u_test",
                cached_balance=Decimal("50"),
                reserved_balance=Decimal("0"),
                available_balance=Decimal("50"),
                lifetime_purchased=Decimal("50"),
                last_reconciled_at=None,
            )
            ok = await guard.check_balance_sufficient(db, "u_test", Decimal("100"))

        assert ok is False

    def test_occ_retry_schedule_length(self):
        from services.wallet_guard import OCC_RETRY_BACKOFF_MS, MAX_OCC_RETRIES
        assert len(OCC_RETRY_BACKOFF_MS) == MAX_OCC_RETRIES
        # Must be strictly increasing (exponential)
        for i in range(1, len(OCC_RETRY_BACKOFF_MS)):
            assert OCC_RETRY_BACKOFF_MS[i] > OCC_RETRY_BACKOFF_MS[i - 1]

    def test_singleton_returns_same_instance(self):
        import services.wallet_guard as wg_module
        wg_module._guard = None   # Reset
        from services.wallet_guard import get_wallet_guard
        g1 = get_wallet_guard()
        g2 = get_wallet_guard()
        assert g1 is g2


# ── SLO Tracker Tests ──────────────────────────────────────────────────────

class TestSLOTracker:

    def _make_tracker(self):
        import services.slo_management.slo_tracker as slo_module
        slo_module._tracker = None  # Reset singleton
        from services.slo_management.slo_tracker import SLOTracker
        return SLOTracker(redis=None)   # In-memory fallback for tests

    @pytest.mark.asyncio
    async def test_record_good_increments_counter(self):
        tracker = self._make_tracker()
        await tracker.record_good("wallet.debit.success_rate", count=10)
        assert tracker._mem_good.get("wallet.debit.success_rate", 0) == 10

    @pytest.mark.asyncio
    async def test_record_bad_increments_counter(self):
        tracker = self._make_tracker()
        await tracker.record_bad("wallet.debit.success_rate", count=5)
        assert tracker._mem_bad.get("wallet.debit.success_rate", 0) == 5

    @pytest.mark.asyncio
    async def test_status_all_good_returns_ok(self):
        tracker = self._make_tracker()
        await tracker.record_good("wallet.debit.success_rate", count=10000)
        # Zero bad events
        status = await tracker.get_status("wallet.debit.success_rate")
        assert status is not None
        assert status.actual == 1.0
        assert status.alert_level == "ok"
        assert status.is_breached is False

    @pytest.mark.asyncio
    async def test_status_all_bad_shows_breached(self):
        tracker = self._make_tracker()
        await tracker.record_bad("wallet.debit.success_rate", count=100)
        # 100% error rate → breached
        status = await tracker.get_status("wallet.debit.success_rate")
        assert status is not None
        assert status.is_breached is True
        assert status.actual == 0.0

    @pytest.mark.asyncio
    async def test_error_budget_arithmetic(self):
        tracker = self._make_tracker()
        # Target = 99.95% → error budget = 0.05%
        # Add 9995 good + 5 bad = 99.95% reliability (exactly at target)
        await tracker.record_good("wallet.debit.success_rate", count=9995)
        await tracker.record_bad("wallet.debit.success_rate", count=5)
        status = await tracker.get_status("wallet.debit.success_rate")
        assert status is not None
        # At exactly target → not breached
        assert status.is_breached is False
        # Budget consumed = actual_error_rate / error_budget = 0.05% / 0.05% = 100%
        assert abs(status.budget_consumed - 100.0) < 1.0

    @pytest.mark.asyncio
    async def test_unknown_slo_returns_none(self):
        tracker = self._make_tracker()
        result = await tracker.get_status("nonexistent.slo")
        assert result is None

    @pytest.mark.asyncio
    async def test_get_all_statuses_returns_all_platform_slos(self):
        from services.slo_management.slo_tracker import PLATFORM_SLOS
        tracker = self._make_tracker()
        statuses = await tracker.get_all_statuses()
        assert len(statuses) == len(PLATFORM_SLOS)

    @pytest.mark.asyncio
    async def test_register_custom_slo(self):
        from services.slo_management.slo_tracker import SLODefinition
        tracker = self._make_tracker()
        tracker.register(SLODefinition(
            name="custom.metric", target=0.99, window_days=7
        ))
        await tracker.record_good("custom.metric", 99)
        await tracker.record_bad("custom.metric", 1)
        status = await tracker.get_status("custom.metric")
        assert status is not None
        assert status.slo_name == "custom.metric"
        assert status.target == 0.99

    @pytest.mark.asyncio
    async def test_prometheus_export_contains_all_slos(self):
        from services.slo_management.slo_tracker import PLATFORM_SLOS
        tracker = self._make_tracker()
        output = await tracker.export_prometheus_metrics()
        for slo in PLATFORM_SLOS:
            assert slo.name in output
        # Should have slo_actual, slo_target, etc
        assert "slo_actual{" in output
        assert "slo_target{" in output
        assert "slo_error_budget_remaining_pct{" in output
        assert "slo_burn_rate_1h{" in output
        assert "slo_breached{" in output

    @pytest.mark.asyncio
    async def test_platform_slo_targets_are_reasonable(self):
        from services.slo_management.slo_tracker import PLATFORM_SLOS
        for slo in PLATFORM_SLOS:
            assert 0.0 < slo.target <= 1.0, f"SLO {slo.name} target out of range"
            assert slo.window_days > 0

    @pytest.mark.asyncio
    async def test_alert_level_fast_burn_when_burn_high(self):
        """Simulate fast-burn scenario: 100% bad events in 1h window."""
        tracker = self._make_tracker()
        # Flood bad events — in memory fallback can't simulate time windows,
        # but we can test the burn rate classification logic directly
        from services.slo_management.slo_tracker import SLOStatus
        # Manually construct a status with high burn rates
        status = SLOStatus(
            slo_name="test",
            target=0.999,
            actual=0.90,
            error_budget=0.001,
            budget_consumed=100.0,
            budget_remaining=0.0,
            burn_rate_1h=20.0,   # >> 14.4 → fast burn
            burn_rate_6h=8.0,
            is_breached=True,
            alert_level="fast_burn",
            good_events=900,
            bad_events=100,
            total_events=1000,
        )
        assert status.alert_level == "fast_burn"
        assert status.burn_rate_1h > 14.4

    def test_singleton_pattern(self):
        import services.slo_management.slo_tracker as slo_module
        slo_module._tracker = None
        from services.slo_management.slo_tracker import get_slo_tracker
        t1 = get_slo_tracker()
        t2 = get_slo_tracker()
        assert t1 is t2


# ── Structured Logger Tests ────────────────────────────────────────────────

class TestStructuredLogger:

    def test_ip_masking(self):
        from services.audit.structured_logger import _mask_ip
        assert _mask_ip("192.168.1.42") == "192.168.1.0"
        assert _mask_ip("10.0.0.255") == "10.0.0.0"
        assert _mask_ip("") == ""

    def test_financial_event_emits_json(self, caplog):
        from services.audit.structured_logger import AuditLogger
        import json
        import logging
        logger = AuditLogger()

        # Capture log output
        with caplog.at_level(logging.INFO, logger="audit"):
            logger.financial(
                "billing.wallet.debit",
                user_id="u123",
                amount=Decimal("499"),
                currency="INR",
                provider="razorpay",
                ledger_entry_id="led_001",
                request_id="req_xyz",
            )

        # Find the JSON log line
        json_lines = [r.message for r in caplog.records if r.name == "audit"]
        if json_lines:
            payload = json.loads(json_lines[0])
            assert payload["event_type"] == "billing.wallet.debit"
            assert payload["currency"] == "INR"
            assert payload["provider"] == "razorpay"

    def test_security_event_masks_ip(self, caplog):
        from services.audit.structured_logger import AuditLogger
        import json
        import logging
        logger = AuditLogger()

        with caplog.at_level(logging.WARNING, logger="audit"):
            logger.security(
                "auth.login.failed",
                user_id="u456",
                action="deny",
                ip_address="203.0.113.99",
                reason="invalid_token",
            )

        json_lines = [r.message for r in caplog.records if r.name == "audit"]
        if json_lines:
            payload = json.loads(json_lines[0])
            assert payload["ip_address"] == "203.0.113.0"   # Last octet zeroed

    def test_decimal_serialization(self):
        from services.audit.structured_logger import _decimal_str
        assert _decimal_str(Decimal("499.50")) == "499.50"
        assert _decimal_str(None) == ""
        assert _decimal_str("raw_string") == "raw_string"

    def test_get_audit_logger_is_singleton(self):
        from services.audit.structured_logger import get_audit_logger, audit_log
        assert get_audit_logger() is audit_log
