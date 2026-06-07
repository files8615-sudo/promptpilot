import pytest
import asyncio
from decimal import Decimal
from contextlib import asynccontextmanager
from unittest.mock import MagicMock, AsyncMock

from database.models import AsyncSessionLocal, Wallet, EnergyLedger, BillingOutbox, Base, engine
from services.billing.fintech_ledger import get_fintech_ledger_service, ConcurrencyException, InsufficientFundsException
from services.coordination.leader_election import LeaderElector
from services.explainability.explainability_engine import ExplainabilityEngine
import services.billing.fintech_ledger as fintech_ledger_module

async def _reset_database():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

@pytest.mark.asyncio
async def test_lock_elision_under_5000_bypass(monkeypatch):
    """
    Verifies that low-value transactions (under 5,000 points) bypass PG advisory lock,
    while high-value transactions (>= 5,000 points) acquire the lock.
    """
    await _reset_database()
    ledger_service = get_fintech_ledger_service()

    # Track if advisory lock was called
    lock_called = False
    actual_lock = fintech_ledger_module.postgresql_advisory_lock

    @asynccontextmanager
    async def spy_advisory_lock(lock_key: str, session=None, fencing_token=None):
        nonlocal lock_called
        lock_called = True
        async with actual_lock(lock_key, session=session, fencing_token=fencing_token):
            yield fencing_token

    monkeypatch.setattr(fintech_ledger_module, "postgresql_advisory_lock", spy_advisory_lock)

    async with AsyncSessionLocal() as session:
        # Pre-seed wallet with 4000.00 points (under 5000)
        wallet = Wallet(
            user_id="user_low_value",
            cached_balance=Decimal("4000.00"),
            reserved_balance=Decimal("0.00"),
            lifetime_purchased=Decimal("4000.00"),
            org_id=1,
            version=1
        )
        session.add(wallet)
        await session.commit()

    # Credit points under lock-elision (under 5,000 balance)
    lock_called = False
    async with AsyncSessionLocal() as session:
        await ledger_service.credit_points(
            session=session,
            user_id="user_low_value",
            amount=Decimal("100.00"),
            reason="low_value_credit",
            idempotency_key="idemp_low_credit"
        )
        await session.commit()

    assert not lock_called, "Advisory lock should have been elided for balance under 5000"

    # Debit points under lock-elision (under 5,000 balance)
    lock_called = False
    async with AsyncSessionLocal() as session:
        await ledger_service.debit_points(
            session=session,
            user_id="user_low_value",
            amount=Decimal("50.00"),
            reason="low_value_debit",
            idempotency_key="idemp_low_debit"
        )
        await session.commit()

    assert not lock_called, "Advisory lock should have been elided for balance under 5000"

    # Pre-seed wallet with 6000.00 points (>= 5000)
    async with AsyncSessionLocal() as session:
        wallet2 = Wallet(
            user_id="user_high_value",
            cached_balance=Decimal("6000.00"),
            reserved_balance=Decimal("0.00"),
            lifetime_purchased=Decimal("6000.00"),
            org_id=2,
            version=1
        )
        session.add(wallet2)
        await session.commit()

    # Credit points with locking (>= 5,000 balance)
    lock_called = False
    async with AsyncSessionLocal() as session:
        await ledger_service.credit_points(
            session=session,
            user_id="user_high_value",
            amount=Decimal("100.00"),
            reason="high_value_credit",
            idempotency_key="idemp_high_credit"
        )
        await session.commit()

    assert lock_called, "Advisory lock should have been acquired for balance >= 5000"


@pytest.mark.asyncio
async def test_atomic_ledger_writes_and_outbox_persists():
    """
    Verifies that ledger credits and outbox logs are written atomically inside a single transaction.
    """
    await _reset_database()
    ledger_service = get_fintech_ledger_service()

    async with AsyncSessionLocal() as session:
        # Pre-seed wallet
        wallet = Wallet(
            user_id="user_atomic",
            cached_balance=Decimal("1000.00"),
            reserved_balance=Decimal("0.00"),
            lifetime_purchased=Decimal("1000.00"),
            org_id=1,
            version=1
        )
        session.add(wallet)
        await session.commit()

    async with AsyncSessionLocal() as session:
        # Run credit operation
        await ledger_service.credit_points(
            session=session,
            user_id="user_atomic",
            amount=Decimal("500.00"),
            reason="bonus",
            idempotency_key="atomic_credit_key"
        )
        await session.commit()

    async with AsyncSessionLocal() as session:
        # Query results
        from sqlalchemy import select
        res_ledger = await session.execute(
            select(EnergyLedger).where(EnergyLedger.idempotency_key == "atomic_credit_key")
        )
        ledger_entry = res_ledger.scalar_one_or_none()
        assert ledger_entry is not None
        assert ledger_entry.delta_points == Decimal("500.00")
        assert ledger_entry.balance_after == Decimal("1500.00")

        res_outbox = await session.execute(
            select(BillingOutbox).where(BillingOutbox.request_id == "atomic_credit_key")
        )
        outbox_entry = res_outbox.scalar_one_or_none()
        assert outbox_entry is not None
        assert outbox_entry.entry_json["user_id"] == "user_atomic"
        assert outbox_entry.entry_json["amount"] == "500.00"
        assert outbox_entry.entry_json["type"] == "credit"


@pytest.mark.asyncio
async def test_cas_version_retry_and_concurrency_exception(monkeypatch):
    """
    Verifies that dynamic lock-elided CAS updates automatically retry up to 3 times
    on version mismatches and raise ConcurrencyException if all attempts fail.
    """
    await _reset_database()
    ledger_service = get_fintech_ledger_service()

    async with AsyncSessionLocal() as session:
        wallet = Wallet(
            user_id="user_retry",
            cached_balance=Decimal("100.00"),
            reserved_balance=Decimal("0.00"),
            lifetime_purchased=Decimal("100.00"),
            org_id=1,
            version=1
        )
        session.add(wallet)
        await session.commit()

    # Case A: CAS fails twice and succeeds on the third attempt
    cas_calls = 0
    actual_cas = ledger_service.execute_cas_update

    async def mock_cas_success_on_third(session, user_id, current_version, new_balance, new_reserved):
        nonlocal cas_calls
        cas_calls += 1
        if cas_calls < 3:
            return False  # simulate collision
        return await actual_cas(session, user_id, current_version, new_balance, new_reserved)

    monkeypatch.setattr(ledger_service, "execute_cas_update", mock_cas_success_on_third)

    async with AsyncSessionLocal() as session:
        await ledger_service.credit_points(
            session=session,
            user_id="user_retry",
            amount=Decimal("50.00"),
            reason="cas_retry_test",
            idempotency_key="idemp_retry_success"
        )
        await session.commit()

    assert cas_calls == 3, f"Expected 3 CAS calls but got {cas_calls}"

    # Case B: CAS fails all 3 attempts, raising ConcurrencyException
    async def mock_cas_always_fail(session, user_id, current_version, new_balance, new_reserved):
        return False

    monkeypatch.setattr(ledger_service, "execute_cas_update", mock_cas_always_fail)

    async with AsyncSessionLocal() as session:
        with pytest.raises(ConcurrencyException):
            await ledger_service.credit_points(
                session=session,
                user_id="user_retry",
                amount=Decimal("50.00"),
                reason="cas_retry_test_fail",
                idempotency_key="idemp_retry_fail"
            )


def test_leader_elector_heartbeat_sleep_frequency():
    """
    Verifies that distributed leader election elector heartbeat sleep interval is flat 5.0 seconds.
    """
    elector = LeaderElector(key="test-key", ttl_ms=10000)
    # Check that keep_alive task specifies a 5.0 interval_sec
    import inspect
    source = inspect.getsource(elector.keep_alive)
    assert "interval_sec = 5.0" in source


def test_explainability_causal_chains_lock_elision():
    """
    Verifies SRE Explainability Engine generates correct plain-English narratives for lock-elision events.
    """
    engine = ExplainabilityEngine()

    elision_incident = {
        "failed_component": "fintech_ledger",
        "lock_elision": True,
        "attempts": 2
    }

    narrative = engine.generate_incident_narrative(elision_incident)
    assert "Lock-Elision Event resolved" in narrative["incident_summary"]
    assert "Compare-and-Swap (CAS)" in narrative["causal_chain_narrative"]
    assert "5,000 points" in narrative["causal_chain_narrative"]
    assert "reconciliation job is active" in narrative["operator_oncall_recommendations"][2]
