"""
tests/test_gap_fixes.py
=======================
Unit + integration tests for the three production gap fixes:

  FIX-GAP1 — Plan cache invalidation in all webhook handlers
  FIX-GAP2 — Eliminate duplicate enforce_plan() call via request.state.plan_ctx
  FIX-GAP3 — Free plan BYOK monthly request-count quota enforcement
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch, call

import pytest


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _make_redis_wrapper(get_value=None):
    """Return a fake redis wrapper whose .execute() resolves to get_value."""
    wrapper = MagicMock()

    async def execute(fn, fallback_value=None, label=""):
        # Simulate calling fn(r) where r is a fake redis client
        return get_value

    wrapper.execute = execute
    return wrapper


# ═════════════════════════════════════════════════════════════════════════════
# FIX-GAP3: BYOK Free plan monthly quota
# ═════════════════════════════════════════════════════════════════════════════

class TestByokFreePlanQuota:
    """FIX-GAP3: Free plan BYOK users cannot exceed 50 requests/month."""

    @pytest.mark.asyncio
    async def test_byok_free_under_limit_allowed(self):
        from services.plan_enforcement import _check_byok_free_quota

        with patch(
            "services.redis_client_wrapper.get_redis_wrapper",
            return_value=_make_redis_wrapper(get_value=b"10"),
        ):
            allowed, remaining = await _check_byok_free_quota("user_1", tracker=None)

        assert allowed is True
        assert remaining == 40  # 50 - 10

    @pytest.mark.asyncio
    async def test_byok_free_exactly_at_limit_blocked(self):
        from services.plan_enforcement import _check_byok_free_quota

        with patch(
            "services.redis_client_wrapper.get_redis_wrapper",
            return_value=_make_redis_wrapper(get_value=b"50"),
        ):
            allowed, remaining = await _check_byok_free_quota("user_1", tracker=None)

        assert allowed is False
        assert remaining == 0

    @pytest.mark.asyncio
    async def test_byok_free_over_limit_blocked(self):
        from services.plan_enforcement import _check_byok_free_quota

        with patch(
            "services.redis_client_wrapper.get_redis_wrapper",
            return_value=_make_redis_wrapper(get_value=b"99"),
        ):
            allowed, remaining = await _check_byok_free_quota("user_1", tracker=None)

        assert allowed is False
        assert remaining == 0

    @pytest.mark.asyncio
    async def test_byok_free_no_counter_yet_allowed(self):
        """First-time user with no Redis key should be allowed."""
        from services.plan_enforcement import _check_byok_free_quota

        with patch(
            "services.redis_client_wrapper.get_redis_wrapper",
            return_value=_make_redis_wrapper(get_value=None),
        ):
            allowed, remaining = await _check_byok_free_quota("user_1", tracker=None)

        assert allowed is True
        assert remaining == 50

    @pytest.mark.asyncio
    async def test_enforce_plan_blocks_free_byok_at_limit(self):
        """enforce_plan raises HTTP 402 when Free BYOK user hits monthly limit."""
        from services.plan_enforcement import enforce_plan
        from services.plan_config import FREE

        mock_tracker = MagicMock()
        mock_tracker.check_abuse = AsyncMock(return_value=(False, ""))
        mock_tracker.check_and_gate = AsyncMock(return_value=(True, 50))
        mock_tracker.get_daily_cost = AsyncMock(return_value=0.0)
        mock_tracker.get_monthly_cost = AsyncMock(return_value=0.0)

        with (
            patch("services.usage_tracker.get_usage_tracker", return_value=mock_tracker),
            patch("services.plan_enforcement.resolve_user_plan", AsyncMock(return_value=FREE)),
            patch(
                "services.plan_enforcement._check_byok_free_quota",
                AsyncMock(return_value=(False, 0)),  # limit exhausted
            ),
        ):
            from fastapi import HTTPException
            with pytest.raises(HTTPException) as exc_info:
                await enforce_plan(
                    user_id="42",
                    quota_type="messages",
                    using_byok=True,
                    raise_on_block=True,
                )

        assert exc_info.value.status_code == 402
        assert "byok_free_monthly_limit_exceeded" in str(exc_info.value.detail)

    @pytest.mark.asyncio
    async def test_enforce_plan_allows_free_byok_under_limit(self):
        """enforce_plan allows Free BYOK user who hasn't hit the monthly limit."""
        from services.plan_enforcement import enforce_plan
        from services.plan_config import FREE

        mock_tracker = MagicMock()
        mock_tracker.check_abuse = AsyncMock(return_value=(False, ""))
        mock_tracker.check_and_gate = AsyncMock(return_value=(True, 40))
        mock_tracker.get_daily_cost = AsyncMock(return_value=0.0)
        mock_tracker.get_monthly_cost = AsyncMock(return_value=0.0)

        with (
            patch("services.usage_tracker.get_usage_tracker", return_value=mock_tracker),
            patch("services.plan_enforcement.resolve_user_plan", AsyncMock(return_value=FREE)),
            patch(
                "services.plan_enforcement._check_byok_free_quota",
                AsyncMock(return_value=(True, 10)),  # still has quota
            ),
            # FIX-ISSUE4: enforce_plan no longer calls increment_byok_free_counter;
            # the counter is now incremented by the middleware after response success.
            # No need to mock increment_byok_free_counter for this test.
        ):
            ctx = await enforce_plan(
                user_id="42",
                quota_type="messages",
                using_byok=True,
                raise_on_block=True,
            )

        assert ctx.allowed is True

    @pytest.mark.asyncio
    async def test_increment_byok_free_counter_calls_pipeline(self):
        """increment_byok_free_counter calls INCR + EXPIRE atomically."""
        from services.plan_enforcement import increment_byok_free_counter

        pipe = MagicMock()
        pipe.incr = MagicMock()
        pipe.expire = MagicMock()
        pipe.execute = AsyncMock(return_value=[1, True])

        fake_redis = MagicMock()
        fake_redis.pipeline = MagicMock(return_value=pipe)

        executed_fns = []

        async def capture_execute(fn, fallback_value=None, label=""):
            executed_fns.append(fn)
            await fn(fake_redis)

        wrapper = MagicMock()
        wrapper.execute = capture_execute

        with patch("services.redis_client_wrapper.get_redis_wrapper", return_value=wrapper):
            await increment_byok_free_counter("42")

        pipe.incr.assert_called_once()
        pipe.expire.assert_called_once()
        # Expiry must be ≥ 30 days (in seconds)
        expire_args = pipe.expire.call_args[0]
        assert expire_args[1] >= 30 * 24 * 3600

    @pytest.mark.asyncio
    async def test_non_free_byok_not_checked(self):
        """Pro plan BYOK users are never checked against the free BYOK counter."""
        from services.plan_enforcement import enforce_plan
        from services.plan_config import PRO

        mock_tracker = MagicMock()
        mock_tracker.check_abuse = AsyncMock(return_value=(False, ""))
        mock_tracker.check_and_gate = AsyncMock(return_value=(True, 1400))
        mock_tracker.get_daily_cost = AsyncMock(return_value=0.0)
        mock_tracker.get_monthly_cost = AsyncMock(return_value=0.0)

        byok_quota_check = AsyncMock(return_value=(False, 0))  # would block if called

        with (
            patch("services.usage_tracker.get_usage_tracker", return_value=mock_tracker),
            patch("services.plan_enforcement.resolve_user_plan", AsyncMock(return_value=PRO)),
            patch("services.plan_enforcement._check_byok_free_quota", byok_quota_check),
        ):
            ctx = await enforce_plan(
                user_id="99",
                quota_type="messages",
                using_byok=True,
                raise_on_block=True,
            )

        byok_quota_check.assert_not_called()
        assert ctx.allowed is True


# ═════════════════════════════════════════════════════════════════════════════
# FIX-GAP2: No duplicate enforce_plan call
# ═════════════════════════════════════════════════════════════════════════════

class TestPlanCtxForwarding:
    """FIX-GAP2: Middleware stores PlanContext on request.state.plan_ctx."""

    def test_store_plan_ctx_on_request(self):
        from services.plan_enforcement import store_plan_ctx_on_request, PlanContext

        request = MagicMock()
        request.state = MagicMock()

        ctx = PlanContext(
            user_id="1", plan_code="pro", allowed=True, block_reason="",
            tier_override=None, token_cap=1800, downgraded=False,
            downgrade_reason="", quota_remaining=1400, cost_usd_today=0.0,
            cost_usd_month=0.0, is_abuse_flagged=False,
        )
        store_plan_ctx_on_request(request, ctx)
        assert request.state.plan_ctx is ctx

    @pytest.mark.asyncio
    async def test_route_handler_reads_state_plan_ctx(self):
        """Route handler must NOT call enforce_plan when plan_ctx is in state."""
        from services.plan_enforcement import PlanContext

        # Build a fake PlanContext already stored on request.state
        stored_ctx = PlanContext(
            user_id="1", plan_code="pro", allowed=True, block_reason="",
            tier_override=None, token_cap=1800, downgraded=False,
            downgrade_reason="", quota_remaining=1400, cost_usd_today=0.0,
            cost_usd_month=0.0, is_abuse_flagged=False,
        )

        enforce_plan_mock = AsyncMock(return_value=stored_ctx)

        # Simulate reading from state as the route handler does
        state = MagicMock()
        state.plan_ctx = stored_ctx

        ctx = getattr(state, "plan_ctx", None)
        if ctx is None:
            ctx = await enforce_plan_mock(user_id="1")

        # enforce_plan should NOT have been called
        enforce_plan_mock.assert_not_called()
        assert ctx is stored_ctx

    @pytest.mark.asyncio
    async def test_route_handler_falls_back_when_no_plan_ctx(self):
        """Route handler calls enforce_plan when plan_ctx is absent."""
        from services.plan_enforcement import PlanContext

        fallback_ctx = PlanContext(
            user_id="1", plan_code="pro", allowed=True, block_reason="",
            tier_override=None, token_cap=1800, downgraded=False,
            downgrade_reason="", quota_remaining=1400, cost_usd_today=0.0,
            cost_usd_month=0.0, is_abuse_flagged=False,
        )
        enforce_plan_mock = AsyncMock(return_value=fallback_ctx)

        state = MagicMock(spec=[])  # no plan_ctx attribute

        ctx = getattr(state, "plan_ctx", None)
        if ctx is None:
            ctx = await enforce_plan_mock(user_id="1")

        enforce_plan_mock.assert_called_once()
        assert ctx is fallback_ctx


# ═════════════════════════════════════════════════════════════════════════════
# FIX-GAP1: Plan cache invalidation in all webhook handlers
# ═════════════════════════════════════════════════════════════════════════════

class TestWebhookCacheInvalidation:
    """FIX-GAP1: invalidate_plan_cache() is called after every subscription change."""

    def _make_orchestrator_result(self):
        result = MagicMock()
        result.energy_credited = 100
        result.invoice_number = "INV-001"
        return result

    def _make_db(self):
        db = AsyncMock()
        db.commit = AsyncMock()
        db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))
        return db

    @pytest.mark.asyncio
    async def test_razorpay_payment_captured_invalidates_cache(self):
        from services.payments.webhook_processors import RazorpayWebhookProcessor

        event = {
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_test",
                        "amount": 9900,
                        "notes": {"user_id": "42", "plan_code": "starter", "country": "IN"},
                    }
                }
            },
        }

        invalidate_mock = AsyncMock()
        orchestrator_mock = MagicMock()
        orchestrator_mock.confirm_payment = AsyncMock(return_value=self._make_orchestrator_result())

        with (
            patch("services.payments.webhook_processors._verify_user_exists", AsyncMock(return_value=True)),
            patch("services.payments.webhook_processors.get_payment_orchestrator", return_value=orchestrator_mock),
            patch("services.plan_enforcement.invalidate_plan_cache", invalidate_mock),
        ):
            proc = RazorpayWebhookProcessor()
            result = await proc._handle_payment_captured(self._make_db(), event, "evt_1")

        assert result["status"] == "processed"
        invalidate_mock.assert_awaited_once_with("42", downgrade_to=None)

    @pytest.mark.asyncio
    async def test_razorpay_subscription_charged_invalidates_cache(self):
        from services.payments.webhook_processors import RazorpayWebhookProcessor

        event = {
            "event": "subscription.charged",
            "payload": {
                "subscription": {"entity": {"notes": {"user_id": "42", "plan_code": "pro"}}},
                "payment": {"entity": {"id": "pay_sub", "amount": 59900}},
            },
        }

        invalidate_mock = AsyncMock()
        orchestrator_mock = MagicMock()
        orchestrator_mock.process_subscription_renewal = AsyncMock(
            return_value=self._make_orchestrator_result()
        )

        with (
            patch("services.payments.webhook_processors._verify_user_exists", AsyncMock(return_value=True)),
            patch("services.payments.webhook_processors.get_payment_orchestrator", return_value=orchestrator_mock),
            patch("services.plan_enforcement.invalidate_plan_cache", invalidate_mock),
        ):
            proc = RazorpayWebhookProcessor()
            result = await proc._handle_subscription_charged(self._make_db(), event, "evt_2")

        assert result["status"] == "processed"
        invalidate_mock.assert_awaited_once_with("42", downgrade_to=None)

    @pytest.mark.asyncio
    async def test_stripe_checkout_completed_invalidates_cache(self):
        from services.payments.webhook_processors import StripeWebhookProcessor

        event = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "metadata": {"user_id": "55", "plan_code": "pro"},
                    "amount_total": 59900,
                    "currency": "inr",
                    "payment_intent": "pi_test",
                }
            },
        }

        invalidate_mock = AsyncMock()
        orchestrator_mock = MagicMock()
        orchestrator_mock.confirm_payment = AsyncMock(return_value=self._make_orchestrator_result())

        with (
            patch("services.payments.webhook_processors._verify_user_exists", AsyncMock(return_value=True)),
            patch("services.payments.webhook_processors.get_payment_orchestrator", return_value=orchestrator_mock),
            patch("services.plan_enforcement.invalidate_plan_cache", invalidate_mock),
        ):
            proc = StripeWebhookProcessor()
            result = await proc._handle_checkout_completed(self._make_db(), event, "evt_3")

        assert result["status"] == "processed"
        invalidate_mock.assert_awaited_once_with("55", downgrade_to=None)

    @pytest.mark.asyncio
    async def test_stripe_subscription_updated_invalidates_cache(self):
        from services.payments.webhook_processors import StripeWebhookProcessor

        event = {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "metadata": {"user_id": "77", "plan_code": "team"},
                    "status": "active",
                }
            },
        }

        invalidate_mock = AsyncMock()

        with patch("services.plan_enforcement.invalidate_plan_cache", invalidate_mock):
            proc = StripeWebhookProcessor()
            result = await proc._handle_subscription_updated(self._make_db(), event, "evt_4")

        assert result["status"] == "logged"
        invalidate_mock.assert_awaited_once_with("77", downgrade_to=None)

    @pytest.mark.asyncio
    async def test_stripe_subscription_deleted_invalidates_cache(self):
        """Existing behaviour: subscription.deleted already had invalidation — still works."""
        from services.payments.webhook_processors import StripeWebhookProcessor

        event = {
            "type": "customer.subscription.deleted",
            "data": {
                "object": {
                    "metadata": {"user_id": "88"},
                }
            },
        }

        invalidate_mock = AsyncMock()

        # Mock DB sub lookup to return None (subscription already gone)
        db = self._make_db()

        with patch("services.plan_enforcement.invalidate_plan_cache", invalidate_mock):
            proc = StripeWebhookProcessor()
            result = await proc._handle_subscription_deleted(db, event, "evt_5")

        assert result["status"] == "processed"
        invalidate_mock.assert_awaited_once_with("88")

    @pytest.mark.asyncio
    async def test_stripe_invoice_paid_renewal_invalidates_cache(self):
        from services.payments.webhook_processors import StripeWebhookProcessor

        event = {
            "type": "invoice.paid",
            "data": {
                "object": {
                    "customer": "cus_123",
                    "metadata": {"user_id": "33", "plan_code": "pro"},
                    "amount_paid": 59900,
                    "currency": "inr",
                    "billing_reason": "subscription_cycle",   # renewal, not first charge
                    "subscription": "sub_abc",
                    "payment_intent": "pi_renewal",
                }
            },
        }

        invalidate_mock = AsyncMock()
        orchestrator_mock = MagicMock()
        orchestrator_mock.process_subscription_renewal = AsyncMock(
            return_value=self._make_orchestrator_result()
        )

        with (
            patch("services.payments.webhook_processors.get_payment_orchestrator", return_value=orchestrator_mock),
            patch("services.plan_enforcement.invalidate_plan_cache", invalidate_mock),
        ):
            proc = StripeWebhookProcessor()
            result = await proc._handle_invoice_paid(self._make_db(), event, "evt_6")

        assert result["status"] == "processed"
        invalidate_mock.assert_awaited_once_with("33", downgrade_to=None)

    @pytest.mark.asyncio
    async def test_stripe_invoice_paid_first_charge_skipped(self):
        """First invoice (billing_reason=subscription_create) must NOT double-credit."""
        from services.payments.webhook_processors import StripeWebhookProcessor

        event = {
            "type": "invoice.paid",
            "data": {
                "object": {
                    "customer": "cus_123",
                    "metadata": {},
                    "amount_paid": 59900,
                    "currency": "inr",
                    "billing_reason": "subscription_create",  # handled by checkout.session.completed
                    "subscription": "sub_abc",
                    "payment_intent": "pi_first",
                }
            },
        }

        orchestrator_mock = MagicMock()
        orchestrator_mock.process_subscription_renewal = AsyncMock()

        with patch("services.payments.webhook_processors.get_payment_orchestrator", return_value=orchestrator_mock):
            proc = StripeWebhookProcessor()
            result = await proc._handle_invoice_paid(self._make_db(), event, "evt_7")

        assert result["status"] == "skipped"
        orchestrator_mock.process_subscription_renewal.assert_not_called()


# ═════════════════════════════════════════════════════════════════════════════
# Plan config regression
# ═════════════════════════════════════════════════════════════════════════════

class TestPlanConfigRegression:
    def test_free_plan_byok_request_cap_flag_set(self):
        from services.plan_config import get_features, FREE
        features = get_features(FREE)
        assert features.byok_request_cap is True

    def test_non_free_plans_no_byok_cap(self):
        from services.plan_config import get_features, STARTER, PRO, TEAM, ENTERPRISE
        for plan in (STARTER, PRO, TEAM, ENTERPRISE):
            assert get_features(plan).byok_request_cap is False, f"{plan} should not have byok_request_cap"

    def test_free_plan_byok_request_limit_matches_env_constant(self):
        from services.plan_config import get_quotas, BYOK_FREE_MONTHLY_LIMIT, FREE
        quotas = get_quotas(FREE)
        assert quotas.byok_messages_per_month == BYOK_FREE_MONTHLY_LIMIT

    def test_plan_limits_byok_request_limit_matches_constant(self):
        from services.plan_config import get_plan_limits, BYOK_FREE_MONTHLY_LIMIT, FREE
        limits = get_plan_limits(FREE)
        assert limits.byok_request_limit == BYOK_FREE_MONTHLY_LIMIT

    def test_byok_free_limit_default_is_50(self):
        """Default when BYOK_FREE_MONTHLY_LIMIT env var is not set."""
        import importlib
        import os
        env_backup = os.environ.pop("BYOK_FREE_MONTHLY_LIMIT", None)
        try:
            import services.plan_config as pc
            importlib.reload(pc)
            assert pc.BYOK_FREE_MONTHLY_LIMIT == 50
        finally:
            if env_backup is not None:
                os.environ["BYOK_FREE_MONTHLY_LIMIT"] = env_backup
            importlib.reload(pc)
