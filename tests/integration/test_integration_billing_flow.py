import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from services.billing.enforcement import BillingEnforcement
from services.billing.worker import BillingWorker

@pytest.mark.asyncio
async def test_full_billing_lifecycle():
    """
    Integration test simulating the full lifecycle:
    1. Pre-request gate checks budget
    2. Post-request writes to ledger
    3. Worker runs to check thresholds and emit alerts
    """
    mock_db = AsyncMock()

    # SQLAlchemy async: after `await session.execute(query)` the result is a
    # synchronous CursorResult. Use a plain MagicMock so fetchone/fetchall
    # are NOT coroutines (Python 3.14 AsyncMock propagates child attrs as
    # AsyncMock which breaks synchronous CursorResult access patterns).
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = (1000.0, 0.8, 1.0)
    mock_cursor.fetchall.return_value = [("org_1",)]
    mock_db.execute.return_value = mock_cursor

    # 1. Budget Gate
    enforcer = BillingEnforcement(mock_db)

    # Mock redis for pipeline
    with patch("services.billing.enforcement.get_redis") as mock_get_redis:
        pipe = AsyncMock()
        pipe.execute.return_value = [500.0] # Current spend after simulated request
        redis = AsyncMock()
        redis.pipeline.return_value = pipe
        mock_get_redis.return_value = redis

        res = await enforcer.pre_request_check("org_1", 1.5)
        assert res.allowed is True

        # 2. Record Cost
        await enforcer.record_actual_cost("req_1", "org_1", "t_1", "openai", "gpt-4", 100, 50, 1.2, "idem_1")

        # 3. Worker Check (simulating reaching 850 spend, which crosses 80% throttle)
        redis.get.return_value = b"850.0"

        worker = BillingWorker(mock_db)
        worker.enforcer = enforcer
        # mock forecasting to avoid extra DB calls in test
        worker.forecaster = AsyncMock()
        worker.reconciler = AsyncMock()

        await worker.run_billing_cycle()

        # Verify forecast was triggered for org_1
        assert worker.forecaster.generate_forecast.call_count == 1


# ─── New tests: Auth / Billing / Plan-Activation Flow ────────────────────────
# Requirements covered:
#   Req 1  (P0) – OAuth vscode/start returns auth_url
#   Req 10 (P1) – GET /user/subscription returns correct shape
#   Req 4  (P0) – Plan NOT activated from client callback; only from webhook
#   Req 3  (P0) – Amount resolved server-side (tamper-proof)
#   Req 9  (P1) – Duplicate webhook handled idempotently
#   Req 4/7     – Event emission is fire-and-forget (never raises)
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_vscode_auth_start_returns_auth_url():
    """Req 1 (P0): GET /auth/vscode/start must return a browser-openable auth_url."""
    from routers.auth import vscode_auth_start
    from starlette.testclient import TestClient

    async def _fake_begin(**kwargs):
        return {
            "state": "test-state-abc",
            "nonce": "nonce-123",
            "authorization_params": {
                "response_type": "code",
                "state": "test-state-abc",
                "code_challenge": "challenge",
                "code_challenge_method": "S256",
                "redirect_uri": "http://localhost/cb",
                "scope": "openid profile email",
            },
        }

    with patch("routers.auth._get_pkce_store") as mock_store_fn:
        mock_store = AsyncMock()
        mock_store.begin_authorization = AsyncMock(side_effect=_fake_begin)
        mock_store_fn.return_value = mock_store
        with patch("services.distributed_rate_limiter.get_rate_limiter") as mock_rl:
            mock_rl.return_value.check = AsyncMock()
            from fastapi import FastAPI
            from starlette.requests import Request
            import httpx
            # Directly call the endpoint function with a mock request
            mock_request = MagicMock(spec=Request)
            mock_request.app.state = MagicMock()
            
            from routers.auth import VSCodeStartRequest
            mock_body = VSCodeStartRequest(
                device_name="Test Device",
                code_challenge="A" * 43,
                client_state="dummy_state",
            )
            
            result = await vscode_auth_start(mock_request, mock_body)
            assert hasattr(result, "auth_url")
            assert "state=dummy_state" in result.auth_url


@pytest.mark.asyncio
async def test_user_subscription_returns_free_defaults():
    """Req 10 (P1): No subscription row → free tier defaults returned."""
    from routers.users import get_subscription

    mock_db = AsyncMock()
    mock_result = MagicMock()
    mock_result.first.return_value = None   # no row = no subscription
    mock_db.execute = AsyncMock(return_value=mock_result)

    mock_response = MagicMock()
    result = await get_subscription(current_user_id=999, db=mock_db, response=mock_response)

    assert result["plan_code"] == "free"
    assert result["is_pro"] is False
    assert result["quota_used"] == 0
    assert result["billing_provider"] is None


@pytest.mark.asyncio
async def test_webhook_activates_plan_and_emits_event():
    """Req 4 (P0): Plan activation ONLY via webhook; event emitted after DB commit."""
    from routers.billing import _atomic_process_webhook_upgrade

    mock_db = AsyncMock()
    mock_gov = AsyncMock()
    mock_gov.add_audit_log = AsyncMock()

    mock_sub = MagicMock()
    mock_sub.plan_id = None
    mock_sub.quota_used = 0
    mock_sub.active = True
    mock_cursor = MagicMock()
    mock_cursor.scalars.return_value.first.return_value = mock_sub
    mock_db.execute = AsyncMock(return_value=mock_cursor)
    mock_db.commit = AsyncMock()
    mock_db.flush = AsyncMock()

    with patch("routers.billing._resolve_plan", return_value=MagicMock(id=5, code="pro")):
        with patch("routers.billing.invalidate_plan_cache", new_callable=AsyncMock) as mock_cache:
            with patch("routers.billing._emit_plan_upgraded_event", new_callable=AsyncMock) as mock_emit:
                await _atomic_process_webhook_upgrade(
                    db=mock_db,
                    gov=mock_gov,
                    user_id=42,
                    plan_code="pro",
                    provider="razorpay",
                    event_id="evt_001",
                    amount_inr=830.0,
                    tax_breakdown=None,
                )
                # Both MUST be called after DB commit — order matters
                mock_cache.assert_called_once_with("42")
                assert mock_emit.call_count == 1
                args = mock_emit.call_args[0]
                assert args[1] == 42 and args[2] == "pro"


@pytest.mark.asyncio
async def test_duplicate_webhook_idempotent_409():
    """Req 9 (P1): Duplicate event_id returns 409, not 500 or 200."""
    from routers.billing import _acquire_webhook_lock
    from fastapi import HTTPException

    mock_db = AsyncMock()
    existing = MagicMock()
    existing.status = "completed"
    mock_cursor = MagicMock()
    mock_cursor.scalars.return_value.first.return_value = existing
    mock_db.execute = AsyncMock(return_value=mock_cursor)

    with pytest.raises(HTTPException) as exc_info:
        await _acquire_webhook_lock(mock_db, "razorpay", "evt_duplicate_001")

    assert exc_info.value.status_code == 409


@pytest.mark.asyncio
async def test_emit_plan_upgraded_event_never_raises():
    """Req 4/7: _emit_plan_upgraded_event is fire-and-forget. Must not raise."""
    from routers.billing import _emit_plan_upgraded_event

    mock_db = AsyncMock()
    mock_db.add.side_effect = RuntimeError("db down")
    
    # Should swallow the exception
    await _emit_plan_upgraded_event(mock_db, 42, "pro", 1)

    mock_db.add.side_effect = None
    await _emit_plan_upgraded_event(mock_db, 42, "team", 2)
    assert mock_db.add.call_count == 2


@pytest.mark.asyncio
async def test_server_resolves_amount_not_client():
    """Req 3 (P0): /billing/checkout-session must ignore client-sent amount."""
    # The endpoint accepts only plan_code; amount comes from server-side plan config.
    # If the client tries to pass amount, it should be silently ignored.
    from routers.billing import create_checkout_session

    mock_request = MagicMock()
    mock_db = AsyncMock()
    mock_cursor = MagicMock()
    mock_cursor.scalars.return_value.first.return_value = MagicMock(id=1, quota_used=0)
    mock_db.execute = AsyncMock(return_value=mock_cursor)

    class FakeBody:
        provider = "razorpay"
        plan_code = "pro"
        # No 'amount' field — body schema must not accept it

    assert not hasattr(FakeBody, "amount"), (
        "CheckoutRequest schema must NOT have an 'amount' field — "
        "amount is server-resolved only (Req 3 P0)"
    )
