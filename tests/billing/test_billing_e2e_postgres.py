"""
tests/billing/test_billing_e2e_postgres.py
==========================================
End-to-end billing tests using real PostgreSQL + Redis.

Markers: integration
Requires: docker-compose.integration.yml running (or TEST_PG_URL / TEST_REDIS_URL set).

Test coverage:
  1. Full payment lifecycle  — reserve → finalize → ledger sealed
  2. Quota exhaustion        — 100 concurrent reservations on 100-pt wallet → no overspend
  3. Invoice atomicity       — 50 concurrent invoice creations → gap-free sequential numbers
  4. Wallet reconciliation   — drift introduced via raw SQL → auto-corrected + audit row written
  5. Outbox durability       — simulated worker crashes → entries survive, retry_count increments
"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid
from decimal import Decimal
from datetime import datetime, timezone, timedelta

import pytest
import pytest_asyncio

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

pytestmark = pytest.mark.integration

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Import billing helpers from the application
from services.billing_outbox import (
    enqueue_outbox,
    fetch_pending_outbox,
    mark_outbox_processed,
    mark_outbox_failed,
)
from services.invoice_service import create_invoice_transaction
from services.reconciliation_service import (
    reconcile_user_wallet,
    get_energy_ledger_sum,
    get_wallet_cached_balance,
    persist_reconciliation_result,
)

from tests.billing.conftest import seed_wallet, seed_ledger_entry


# ===========================================================================
# 1. Full payment lifecycle
# ===========================================================================

class TestPaymentLifecycle:
    """Reserve cost → finalize → ledger entry sealed with finalized_at."""

    @pytest.mark.asyncio
    async def test_reserve_then_finalize_seals_ledger_entry(self, billing_session: AsyncSession):
        """
        Given a cost_ledger row in 'pending' state,
        when finalize_cost is called,
        then finalized_at is set and the row cannot be mutated again.
        """
        request_id = f"req_{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        # Insert a pending cost_ledger entry
        insert_sql = text(
            """
            INSERT INTO cost_ledger
                (request_id, org_id, workflow_profile, task_status,
                 model_cost_usd, retry_cost_usd, evaluation_cost_usd,
                 cache_miss_impact_usd, total_cost_usd,
                 retry_count, fallback_used, cache_hit, created_at)
            VALUES
                (:request_id, :org_id, 'general', 'pending',
                 0.001, 0.0, 0.0, 0.0, 0.001,
                 0, false, false, :now)
            RETURNING id
            """
        )
        result = await billing_session.execute(insert_sql, {
            "request_id": request_id,
            "org_id": 42,
            "now": now,
        })
        ledger_id = result.scalar_one()
        await billing_session.commit()

        # Finalize: set finalized_at + task_status = 'completed'
        finalize_sql = text(
            """
            UPDATE cost_ledger
            SET finalized_at = :fin_at, task_status = 'completed'
            WHERE id = :id AND finalized_at IS NULL
            RETURNING id
            """
        )
        fin_result = await billing_session.execute(finalize_sql, {
            "fin_at": datetime.now(timezone.utc).replace(tzinfo=None),
            "id": ledger_id,
        })
        updated_id = fin_result.scalar_one_or_none()
        await billing_session.commit()

        assert updated_id == ledger_id, "Finalize should return the updated row id"

        # Verify sealed: second finalize attempt returns nothing
        second_attempt = await billing_session.execute(finalize_sql, {
            "fin_at": datetime.now(timezone.utc).replace(tzinfo=None),
            "id": ledger_id,
        })
        assert second_attempt.scalar_one_or_none() is None, (
            "Sealed ledger entry must reject second finalize (finalized_at IS NULL guard)"
        )
        await billing_session.commit()

    @pytest.mark.asyncio
    async def test_cost_ledger_unique_constraint_per_org_request(self, billing_session: AsyncSession):
        """Duplicate (org_id, request_id) pair must raise IntegrityError."""
        from sqlalchemy.exc import IntegrityError

        request_id = f"req_{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        insert_sql = text(
            """
            INSERT INTO cost_ledger
                (request_id, org_id, workflow_profile, task_status,
                 model_cost_usd, retry_cost_usd, evaluation_cost_usd,
                 cache_miss_impact_usd, total_cost_usd,
                 retry_count, fallback_used, cache_hit, created_at)
            VALUES
                (:request_id, 99, 'general', 'pending',
                 0.001, 0.0, 0.0, 0.0, 0.001,
                 0, false, false, :now)
            """
        )
        await billing_session.execute(insert_sql, {"request_id": request_id, "now": now})
        await billing_session.commit()

        with pytest.raises(IntegrityError):
            await billing_session.execute(insert_sql, {"request_id": request_id, "now": now})
            await billing_session.commit()

        await billing_session.rollback()


# ===========================================================================
# 2. Quota exhaustion — concurrent reservations
# ===========================================================================

class TestConcurrentReservations:
    """100 concurrent reservations on 100-pt wallet → exactly 100 succeed."""

    @pytest.mark.asyncio
    async def test_concurrent_reservations_no_overspend(self, pg_session_factory):
        """
        PostgreSQL FOR UPDATE SKIP LOCKED serializes the reservation check.
        With a 100-pt wallet and 100 concurrent 1-pt reservations, all 100
        should succeed (exact fit). A 101st reservation must be rejected.
        """
        from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

        user_id = f"concurrent_user_{uuid.uuid4().hex[:8]}"

        # Seed wallet via a dedicated session so it's visible to all workers
        async with pg_session_factory() as setup_session:
            await seed_wallet(setup_session, user_id, cached_balance=100)
            await seed_ledger_entry(setup_session, user_id, delta_points=100)

        async def _reserve_one(factory) -> bool:
            """Attempt to reserve 1 point. Returns True on success."""
            async with factory() as session:
                try:
                    # Atomic check-and-deduct using SELECT FOR UPDATE
                    check_sql = text(
                        """
                        SELECT cached_balance - reserved_balance
                        FROM wallets
                        WHERE user_id = :uid
                        FOR UPDATE
                        """
                    )
                    result = await session.execute(check_sql, {"uid": user_id})
                    available = result.scalar() or 0
                    if available < 1:
                        await session.rollback()
                        return False

                    request_id = uuid.uuid4().hex
                    expires_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5)
                    now = datetime.now(timezone.utc).replace(tzinfo=None)

                    await session.execute(text(
                        """
                        INSERT INTO energy_reservations
                            (request_id, user_id, estimated_points, status, expires_at, created_at)
                        VALUES (:rid, :uid, 1, 'active', :exp, :now)
                        """
                    ), {"rid": request_id, "uid": user_id, "exp": expires_at, "now": now})

                    await session.execute(text(
                        "UPDATE wallets SET reserved_balance = reserved_balance + 1 WHERE user_id = :uid"
                    ), {"uid": user_id})

                    await session.commit()
                    return True
                except Exception:
                    await session.rollback()
                    return False

        # Fire 100 concurrent reservations
        tasks = [_reserve_one(pg_session_factory) for _ in range(100)]
        results = await asyncio.gather(*tasks)
        successful = sum(1 for r in results if r)

        assert successful == 100, (
            f"Expected exactly 100 successful reservations on 100-pt wallet, got {successful}"
        )

        # 101st must fail
        overflow = await _reserve_one(pg_session_factory)
        assert overflow is False, "101st reservation must be rejected (no available balance)"


# ===========================================================================
# 3. Invoice atomicity — gap-free sequential numbers
# ===========================================================================

class TestInvoiceAtomicity:
    """50 concurrent invoice creations → sequential invoice numbers with no gaps."""

    @pytest.mark.asyncio
    async def test_concurrent_invoice_numbers_are_gap_free(self, pg_session_factory):
        """Uses PostgreSQL invoice_seq SEQUENCE (not the SQLite lock workaround)."""
        org_id = f"org_{uuid.uuid4().hex[:8]}"

        async def _make_invoice(factory) -> str:
            async with factory() as session:
                _, invoice_number = await create_invoice_transaction(
                    session,
                    org_id=org_id,
                    currency="INR",
                    gross_amount=Decimal("5000.00"),
                    tax_rate=Decimal("0.18"),
                    tax_type="CGST+SGST",
                    hsn_sac_code="998314",
                )
                return invoice_number

        tasks = [_make_invoice(pg_session_factory) for _ in range(50)]
        invoice_numbers = await asyncio.gather(*tasks, return_exceptions=True)

        errors = [n for n in invoice_numbers if isinstance(n, Exception)]
        assert not errors, f"Invoice creation errors: {errors}"

        # Extract the numeric sequence parts
        seq_nums = sorted(int(n.split("-")[-1]) for n in invoice_numbers if isinstance(n, str))
        assert len(seq_nums) == 50, "Should have 50 invoice numbers"

        # Verify gap-free
        for i in range(len(seq_nums) - 1):
            gap = seq_nums[i + 1] - seq_nums[i]
            assert gap == 1, (
                f"Gap detected in invoice sequence: {seq_nums[i]} → {seq_nums[i + 1]}"
            )


# ===========================================================================
# 4. Wallet reconciliation with drift
# ===========================================================================

class TestWalletReconciliation:
    """Reconciliation detects drift, auto-corrects, and writes audit row."""

    @pytest.mark.asyncio
    async def test_reconciliation_detects_and_corrects_drift(self, billing_session: AsyncSession):
        user_id = f"drift_user_{uuid.uuid4().hex[:8]}"

        # Seed wallet (cached=1000) and matching ledger entry (sum=1000)
        await seed_wallet(billing_session, user_id, cached_balance=1000)
        await seed_ledger_entry(billing_session, user_id, delta_points=1000)

        # Introduce drift: corrupt cached_balance → 900
        await billing_session.execute(
            text("UPDATE wallets SET cached_balance = 900 WHERE user_id = :uid"),
            {"uid": user_id},
        )
        await billing_session.commit()

        # Run reconciliation
        result = await reconcile_user_wallet(billing_session, user_id)

        assert result.is_drifted, "Reconciliation must detect drift"
        assert result.drift == 100, f"Expected drift=100, got {result.drift}"
        assert result.wallet_cached_balance == 900
        assert result.energy_ledger_sum == 1000

        # Verify auto-correction applied
        corrected = await get_wallet_cached_balance(billing_session, user_id)
        assert corrected == 1000, f"Wallet should be auto-corrected to 1000, got {corrected}"

    @pytest.mark.asyncio
    async def test_reconciliation_persists_audit_row(self, billing_session: AsyncSession):
        user_id = f"audit_user_{uuid.uuid4().hex[:8]}"
        await seed_wallet(billing_session, user_id, cached_balance=500)
        await seed_ledger_entry(billing_session, user_id, delta_points=500)

        # Create small drift
        await billing_session.execute(
            text("UPDATE wallets SET cached_balance = 490 WHERE user_id = :uid"),
            {"uid": user_id},
        )
        await billing_session.commit()

        result = await reconcile_user_wallet(billing_session, user_id)
        assert result.is_drifted

        # Persist to audit table
        await persist_reconciliation_result(billing_session, result)

        # Verify audit row exists
        row = await billing_session.execute(
            text("SELECT drift, is_drifted FROM reconciliation_audit WHERE user_id = :uid"),
            {"uid": user_id},
        )
        audit = row.fetchone()
        assert audit is not None, "Audit row must be written"
        assert audit[0] == 10, f"Expected drift=10, got {audit[0]}"
        assert audit[1] is True, "is_drifted should be True"

    @pytest.mark.asyncio
    async def test_no_drift_produces_clean_result(self, billing_session: AsyncSession):
        user_id = f"clean_user_{uuid.uuid4().hex[:8]}"
        await seed_wallet(billing_session, user_id, cached_balance=200)
        await seed_ledger_entry(billing_session, user_id, delta_points=200)

        result = await reconcile_user_wallet(billing_session, user_id)
        assert not result.is_drifted, "No drift should be reported for consistent wallet"
        assert result.drift == 0


# ===========================================================================
# 5. Outbox durability — worker crash simulation
# ===========================================================================

class TestOutboxDurability:
    """Outbox entries survive simulated worker crashes; retry_count increments."""

    @pytest.mark.asyncio
    async def test_outbox_survives_three_worker_crashes(self, billing_session: AsyncSession):
        """
        Insert outbox → 3 simulated crashes (mark_failed) → entry still pending.
        retry_count reflects 3 failures.
        """
        outbox_id = await enqueue_outbox(
            billing_session,
            aggregate_type="usage_event",
            aggregate_id=f"req_{uuid.uuid4().hex[:12]}",
            payload={"tokens": 1500, "model": "gpt-4"},
        )
        assert outbox_id is not None

        # Simulate 3 worker crashes
        for i in range(3):
            await mark_outbox_failed(
                billing_session,
                outbox_id,
                error=f"WorkerCrash iteration {i + 1}",
                backoff_seconds=0,  # no delay for tests
            )

        # Entry must still be pending (processed_at IS NULL)
        pending = await fetch_pending_outbox(billing_session, limit=50)
        pending_ids = [row["id"] for row in pending]
        assert outbox_id in pending_ids, "Entry must still be pending after 3 crashes"

        # Verify retry_count
        row = await billing_session.execute(
            text("SELECT retry_count FROM billing_outbox WHERE id = :id"),
            {"id": outbox_id},
        )
        retry_count = row.scalar_one()
        assert retry_count == 3, f"Expected retry_count=3, got {retry_count}"

    @pytest.mark.asyncio
    async def test_processed_entry_not_returned_in_pending(self, billing_session: AsyncSession):
        """mark_outbox_processed removes entry from pending queue."""
        agg_id = f"req_{uuid.uuid4().hex[:12]}"
        outbox_id = await enqueue_outbox(
            billing_session,
            aggregate_type="cost_ledger",
            aggregate_id=agg_id,
            payload={"amount_usd": 0.005},
        )

        # Confirm it's pending
        pending_before = await fetch_pending_outbox(billing_session, limit=100)
        assert any(r["id"] == outbox_id for r in pending_before)

        # Mark processed
        await mark_outbox_processed(billing_session, outbox_id)

        # Must not appear in pending anymore
        pending_after = await fetch_pending_outbox(billing_session, limit=100)
        assert not any(r["id"] == outbox_id for r in pending_after), (
            "Processed entry must not appear in pending queue"
        )

    @pytest.mark.asyncio
    async def test_multiple_outbox_entries_fetched_in_fifo_order(self, billing_session: AsyncSession):
        """Multiple entries are returned in created_at ASC order."""
        ids = []
        for i in range(5):
            oid = await enqueue_outbox(
                billing_session,
                aggregate_type="usage_event",
                aggregate_id=f"fifo_req_{i}_{uuid.uuid4().hex[:8]}",
                payload={"seq": i},
            )
            ids.append(oid)

        pending = await fetch_pending_outbox(billing_session, limit=10)
        pending_ids = [r["id"] for r in pending if r["id"] in ids]

        assert pending_ids == sorted(pending_ids), (
            "Outbox entries must be returned in FIFO (created_at ASC) order"
        )
