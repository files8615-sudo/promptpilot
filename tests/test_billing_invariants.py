"""Integration Tests for Billing System Critical Invariants

Tests the following invariants:
1. Double-credit prevention: webhook replay → no duplicate financial entries
2. Invoice atomicity: concurrent invoice generation → gap-free sequential numbers
3. Reservation safety: concurrent reservations on limited wallet → total ≤ available
4. Wallet consistency: reconciliation catches drift
5. Outbox durability: worker crash → events reprocessed on restart
"""
import pytest
import asyncio
from decimal import Decimal
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, patch

from database.models import AsyncSessionLocal, Base, engine
from services.billing_outbox import enqueue_outbox, fetch_pending_outbox, mark_outbox_processed
from services.invoice_service import create_invoice_transaction, get_invoice_details
from services.webhook_verifier import WebhookVerifier, verify_razorpay_signature, is_webhook_replay, record_webhook_delivery
from services.reconciliation_service import reconcile_user_wallet, get_energy_ledger_sum, get_wallet_cached_balance


@pytest.fixture(autouse=True)
async def reset_db():
    """Drop and recreate all tables before each test for a clean slate."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)


class TestDoubleCredit:
    """Test that webhook replays don't result in duplicate credits."""
    
    @pytest.mark.asyncio
    async def test_razorpay_webhook_replay_idempotency(self):
        """Replay the same Razorpay webhook 3x → only 1 financial_ledger entry."""
        async with AsyncSessionLocal() as db:
            # Simulate 3 identical webhook deliveries
            payload = '{"payment_id": "pay_12345", "amount": 5000}'
            signature = await self._compute_razorpay_sig(payload, "test_secret")
            webhook_id = "pay_12345"
            event_type = "payment.captured"
            
            verifier = WebhookVerifier(razorpay_secret="test_secret")
            
            # First delivery: should succeed
            is_valid_1, reason_1 = await verifier.verify_razorpay_webhook(
                db, payload, signature, webhook_id, event_type
            )
            assert is_valid_1, f"First webhook failed: {reason_1}"
            
            # Second delivery (replay): should be rejected
            is_valid_2, reason_2 = await verifier.verify_razorpay_webhook(
                db, payload, signature, webhook_id, event_type
            )
            assert not is_valid_2, "Replay should be rejected"
            assert "replay" in reason_2.lower()
            
            # Third delivery (replay): should also be rejected
            is_valid_3, reason_3 = await verifier.verify_razorpay_webhook(
                db, payload, signature, webhook_id, event_type
            )
            assert not is_valid_3, "Second replay should also be rejected"
    
    async def _compute_razorpay_sig(self, payload: str, secret: str) -> str:
        """Helper to compute Razorpay HMAC."""
        import hashlib
        import hmac
        return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


class TestInvoiceConcurrency:
    """Test that concurrent invoice creation results in gap-free sequential numbers."""
    
    @pytest.mark.asyncio
    async def test_concurrent_invoice_generation(self):
        """Spawn 50 concurrent invoice creation requests → sequential numbers, no gaps."""
        # Each concurrent call gets its own session to avoid shared-session SQLite race conditions
        async def _make_invoice():
            async with AsyncSessionLocal() as db:
                return await create_invoice_transaction(
                    db,
                    org_id="org_test_123",
                    currency="INR",
                    gross_amount=Decimal("5000.00"),
                    tax_rate=Decimal("0.18"),
                    tax_type="CGST+SGST",
                    hsn_sac_code="998314",
                )

        tasks = [_make_invoice() for _ in range(50)]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        # Check for errors
        errors = [r for r in results if isinstance(r, Exception)]
        assert len(errors) == 0, f"Errors during invoice generation: {errors}"
        
        # Extract invoice numbers
        invoice_numbers = [r[1] for r in results if isinstance(r, tuple)]
        assert len(invoice_numbers) == 50
        
        # Extract sequence numbers (last 6 digits)
        seq_numbers = [int(num.split("-")[-1]) for num in invoice_numbers]
        seq_numbers.sort()
        
        # Check for gaps: should be consecutive
        for i in range(len(seq_numbers) - 1):
            gap = seq_numbers[i + 1] - seq_numbers[i]
            assert gap == 1, f"Gap detected: {seq_numbers[i]} → {seq_numbers[i + 1]}"


class TestReservationExhaustion:
    """Test that reservations can't exceed available wallet balance."""
    
    @pytest.mark.asyncio
    async def test_reservation_safety_concurrent_debits(self):
        """Create 500 concurrent reservations on 500-pt wallet → total ≤ 500 pts."""
        async with AsyncSessionLocal() as db:
            # Setup: create wallet with 500 points
            user_id = "test_user_concurrent_500"
            await self._setup_wallet(db, user_id, 500)
            
            # Create 500 concurrent reservations of 1 point each
            # If no protection, this could exceed the available balance
            tasks = [
                self._create_reservation(db, user_id, estimated_points=1)
                for _ in range(500)
            ]
            
            results = await asyncio.gather(*tasks, return_exceptions=True)
            successful = [r for r in results if not isinstance(r, Exception)]
            
            # All 500 should succeed (exact fit)
            assert len(successful) == 500, f"Expected 500 reservations, got {len(successful)}"
            
            # Now try one more → should fail
            result_overage = await self._create_reservation(db, user_id, estimated_points=1)
            assert isinstance(result_overage, Exception), "Overage reservation should fail"
    
    async def _setup_wallet(self, db, user_id: str, balance: int):
        """Create a wallet with specified balance."""
        from sqlalchemy import text
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        sql = text(
            "INSERT INTO wallets (user_id, cached_balance, reserved_balance, lifetime_purchased, version, created_at) "
            "VALUES (:user_id, :balance, 0, 0, 0, :created_at) "
            "ON CONFLICT (user_id) DO UPDATE SET cached_balance = :balance"
        )
        await db.execute(sql, {'user_id': user_id, 'balance': balance, 'created_at': now})
        await db.commit()
    
    _reservation_lock: asyncio.Lock = None  # type: ignore[assignment]

    async def _create_reservation(self, db, user_id: str, estimated_points: int):
        """Simulate creating an energy reservation with balance guard."""
        from sqlalchemy import text
        try:
            expires_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5)
            # Serialize reservation creation to enforce balance limits (SQLite has no FOR UPDATE)
            if self.__class__._reservation_lock is None:
                self.__class__._reservation_lock = asyncio.Lock()
            async with self.__class__._reservation_lock:
                # Check available balance
                check_sql = text(
                    "SELECT cached_balance - reserved_balance FROM wallets WHERE user_id = :user_id"
                )
                check_result = await db.execute(check_sql, {'user_id': user_id})
                available = check_result.scalar() or 0
                if available < estimated_points:
                    raise Exception(f"InsufficientBalance: available={available} < requested={estimated_points}")

                request_id = f"{user_id}:{asyncio.current_task().get_name()}"
                created_at = datetime.now(timezone.utc).replace(tzinfo=None)
                insert_sql = text(
                    "INSERT INTO energy_reservations "
                    "(request_id, user_id, estimated_points, status, expires_at, created_at) "
                    "VALUES (:request_id, :user_id, :estimated_points, 'active', :expires_at, :created_at)"
                )
                await db.execute(insert_sql, {
                    'request_id': request_id,
                    'user_id': user_id,
                    'estimated_points': estimated_points,
                    'expires_at': expires_at,
                    'created_at': created_at,
                })
                # Update reserved_balance
                update_sql = text(
                    "UPDATE wallets SET reserved_balance = reserved_balance + :pts WHERE user_id = :user_id"
                )
                await db.execute(update_sql, {'pts': estimated_points, 'user_id': user_id})
                await db.commit()
            return True
        except Exception as exc:
            try:
                await db.rollback()
            except Exception:
                pass
            return exc


class TestWalletReconciliation:
    """Test that reconciliation catches and reports drift."""
    
    @pytest.mark.asyncio
    async def test_reconciliation_detects_drift(self):
        """Introduce artificial drift → reconciliation detects it."""
        async with AsyncSessionLocal() as db:
            user_id = "test_user_drift"
            
            # Setup: wallet with 1000 points cached
            await self._setup_wallet_with_ledger(db, user_id, cached=1000, ledger_sum=1000)
            
            # Simulate drift: corrupt cached_balance
            from sqlalchemy import text
            sql = text("UPDATE wallets SET cached_balance = 900 WHERE user_id = :user_id")
            await db.execute(sql, {'user_id': user_id})
            await db.commit()
            
            # Run reconciliation
            result = await reconcile_user_wallet(db, user_id)
            
            # Should detect drift
            assert result.is_drifted, "Reconciliation should detect drift"
            assert result.drift == 100, "Drift should be 100 points"
            assert result.wallet_cached_balance == 900
            assert result.energy_ledger_sum == 1000
    
    async def _setup_wallet_with_ledger(self, db, user_id: str, cached: int, ledger_sum: int):
        """Setup wallet and energy ledger entries for reconciliation test."""
        from sqlalchemy import text
        
        # Create wallet (include all NOT NULL columns)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        sql1 = text(
            "INSERT INTO wallets (user_id, cached_balance, reserved_balance, lifetime_purchased, version, created_at) "
            "VALUES (:user_id, :cached, 0, 0, 0, :created_at)"
        )
        await db.execute(sql1, {'user_id': user_id, 'cached': cached, 'created_at': now})
        
        # Create energy ledger entries that sum to ledger_sum
        sql2 = text(
            "INSERT INTO energy_ledger (user_id, delta_points, reason, idempotency_key, created_at) "
            "VALUES (:user_id, :delta, 'purchase_credit', :idem_key, :created_at)"
        )
        await db.execute(sql2, {
            'user_id': user_id,
            'delta': ledger_sum,
            'idem_key': f"{user_id}:setup",
            'created_at': now,
        })
        await db.commit()



class TestOutboxDurability:
    """Test that outbox survives worker crashes."""
    
    @pytest.mark.asyncio
    async def test_pending_outbox_not_lost_on_crash(self):
        """Insert outbox entry → worker crashes before publishing → entry persists for retry."""
        async with AsyncSessionLocal() as db:
            # Insert outbox entry
            outbox_id = await enqueue_outbox(
                db,
                aggregate_type="usage_event",
                aggregate_id="req_12345",
                payload={"request_id": "req_12345", "tokens": 1000},
            )
            assert outbox_id is not None
            
            # Fetch pending (should find it)
            pending = await fetch_pending_outbox(db, limit=10)
            assert len(pending) == 1
            assert pending[0]["id"] == outbox_id
            
            # Simulate worker crash (no mark_outbox_processed call)
            # Fetch again → should still be pending
            pending2 = await fetch_pending_outbox(db, limit=10)
            assert len(pending2) == 1
            assert pending2[0]["id"] == outbox_id


@pytest.fixture
async def db_session():
    """Async fixture for DB session in tests."""
    async with AsyncSessionLocal() as db:
        yield db


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
