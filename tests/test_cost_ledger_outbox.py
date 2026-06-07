from datetime import timedelta

import pytest
from sqlalchemy import func, select

from database.models import AsyncSessionLocal, Base, BillingOutbox, CostLedger, engine
from services import cost_ledger_service
from services.cost_ledger_service import (
    CostLedgerEntry,
    CostLedgerService,
    billing_outbox_retry_delay,
    is_billing_outbox_retry_due,
    pending_billing_outbox_count,
    persist_failed_cost_ledger_entry,
    reconcile_billing_outbox,
)


async def _reset_database():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)


def _entry(request_id: str = "outbox-req") -> CostLedgerEntry:
    return CostLedgerEntry(
        request_id=request_id,
        trace_id=f"trace-{request_id}",
        user_id=911,
        organization_id=901,
        org_id=901,
        workflow_profile="general",
        task_status="success",
        model_cost_usd=1.0,
        retry_cost_usd=0.0,
        evaluation_cost_usd=0.0,
        cache_miss_impact_usd=0.0,
        total_cost_usd=1.0,
        retry_count=0,
        fallback_used=False,
        cache_hit=True,
        failure_reason=None,
        cost_breakdown={"source": "test"},
    )


async def _count_ledger_rows(db, request_id: str) -> int:
    result = await db.execute(
        select(func.count(CostLedger.id)).where(CostLedger.request_id == request_id)
    )
    return int(result.scalar_one() or 0)


@pytest.mark.asyncio
async def test_reconcile_billing_outbox_successfully_records_and_marks_processed():
    await _reset_database()
    entry = _entry("outbox-success")

    async with AsyncSessionLocal() as db:
        outbox_row = await persist_failed_cost_ledger_entry(db, entry)
        assert outbox_row.processed_at is None
        assert await pending_billing_outbox_count(db) == 1

        stats = await reconcile_billing_outbox(db)

        assert stats == {"processed": 1, "failed": 0, "skipped": 0}
        assert await pending_billing_outbox_count(db) == 0
        assert await _count_ledger_rows(db, entry.request_id) == 1

        refreshed = await db.get(BillingOutbox, outbox_row.id)
        assert refreshed.processed_at is not None
        assert refreshed.last_error is None


@pytest.mark.asyncio
async def test_reconcile_failure_increments_retry_and_backoff_helper_controls_eligibility(monkeypatch):
    await _reset_database()
    entry = _entry("outbox-retry")

    async def failing_record(self, ledger_entry):
        raise RuntimeError("primary ledger unavailable")

    monkeypatch.setattr(cost_ledger_service.CostLedgerService, "record", failing_record)

    async with AsyncSessionLocal() as db:
        outbox_row = await persist_failed_cost_ledger_entry(db, entry)
        created_at = outbox_row.created_at

        stats = await reconcile_billing_outbox(db, now=created_at)

        assert stats == {"processed": 0, "failed": 1, "skipped": 0}
        refreshed = await db.get(BillingOutbox, outbox_row.id)
        assert refreshed.retry_count == 1
        assert "primary ledger unavailable" in refreshed.last_error

        assert billing_outbox_retry_delay(0) == timedelta(seconds=0)
        assert billing_outbox_retry_delay(1) == timedelta(seconds=1)
        assert billing_outbox_retry_delay(2) == timedelta(seconds=10)
        assert billing_outbox_retry_delay(3) == timedelta(seconds=60)
        assert billing_outbox_retry_delay(4) == timedelta(minutes=5)
        assert billing_outbox_retry_delay(5) == timedelta(hours=1)
        assert billing_outbox_retry_delay(99) == timedelta(hours=1)

        assert not is_billing_outbox_retry_due(
            refreshed,
            now=created_at + timedelta(milliseconds=500),
        )
        assert is_billing_outbox_retry_due(
            refreshed,
            now=created_at + timedelta(seconds=1),
        )
        assert not is_billing_outbox_retry_due(
            refreshed,
            now=created_at + timedelta(hours=25),
        )


@pytest.mark.asyncio
async def test_reconcile_billing_outbox_is_idempotent_when_ledger_already_exists():
    await _reset_database()
    entry = _entry("outbox-idempotent")

    async with AsyncSessionLocal() as db:
        await persist_failed_cost_ledger_entry(db, entry)
        await CostLedgerService(db).record(entry)

        first_stats = await reconcile_billing_outbox(db)
        second_stats = await reconcile_billing_outbox(db)

        assert first_stats == {"processed": 1, "failed": 0, "skipped": 0}
        assert second_stats == {"processed": 0, "failed": 0, "skipped": 0}
        assert await pending_billing_outbox_count(db) == 0
        assert await _count_ledger_rows(db, entry.request_id) == 1
