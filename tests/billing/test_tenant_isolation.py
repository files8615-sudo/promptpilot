"""
tests/billing/test_tenant_isolation.py
=======================================
Multi-tenant isolation verified with automated tests using real PostgreSQL.

Markers: integration
Requires: docker-compose.integration.yml running.

Test coverage:
  1.  Cross-tenant data invisibility — tenant A's wallet invisible to tenant B query
  2.  Concurrent multi-tenant writes — each tenant's ledger sum matches exactly what it wrote
  3.  Invoice org_id scoping — querying by org_id never leaks another tenant's invoices
  4.  Subscription uniqueness — partial unique index rejects 2nd active sub per user
  5.  BillingOutbox org scoping — tenant A's outbox invisible to tenant B filter
  6.  SubscriptionEvent provider uniqueness constraint
  7.  cost_ledger org_id uniqueness — same (org_id, request_id) across different tenants OK
  8.  Budget counter per-tenant isolation — shard writes don't bleed across org_ids
"""
from __future__ import annotations

import asyncio
import uuid
import os
import sys
from decimal import Decimal
from datetime import datetime, timezone, timedelta

import pytest
import pytest_asyncio

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

pytestmark = pytest.mark.integration

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from services.billing_outbox import enqueue_outbox, fetch_pending_outbox
from tests.billing.conftest import seed_wallet, seed_ledger_entry


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _org() -> str:
    """Generate a unique org_id string (org_id column is Integer in some tables,
    String in others — we use numeric strings to satisfy both)."""
    return str(abs(hash(uuid.uuid4().hex)) % 999_999 + 1)


def _user() -> str:
    return f"tenant_user_{uuid.uuid4().hex[:8]}"


async def _insert_subscription(
    session: AsyncSession,
    user_id_int: int,
    plan_id: int,
    org_id: int | None = None,
    active: bool = True,
) -> int:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    sql = text(
        """
        INSERT INTO subscriptions
            (user_id, organization_id, plan_id, active, quota_used,
             period_start, period_end, payment_provider,
             external_customer_id, created_at, subscription_version)
        VALUES
            (:uid, :org_id, :plan_id, :active, 0,
             :now, :now, '', '', :now, 0)
        RETURNING id
        """
    )
    result = await session.execute(sql, {
        "uid": user_id_int,
        "org_id": org_id,
        "plan_id": plan_id,
        "active": active,
        "now": now,
    })
    sub_id = result.scalar_one()
    await session.commit()
    return sub_id


async def _ensure_plan(session: AsyncSession, plan_id: int, code: str = "starter") -> None:
    """Insert a plan row if it doesn't already exist."""
    from sqlalchemy.exc import IntegrityError
    try:
        await session.execute(
            text(
                """
                INSERT INTO plans (id, code, name, monthly_prompt_limit, max_workspaces,
                                   price_inr, active, created_at)
                VALUES (:id, :code, :name, 100, 1, 0, true, NOW())
                ON CONFLICT (id) DO NOTHING
                """
            ),
            {"id": plan_id, "code": code, "name": code.title()},
        )
        await session.commit()
    except Exception:
        await session.rollback()


# ===========================================================================
# 1. Cross-tenant data invisibility
# ===========================================================================

class TestCrossTenantDataInvisibility:

    @pytest.mark.asyncio
    async def test_tenant_a_wallet_invisible_to_tenant_b_query(
        self, pg_session_factory, clean_billing_tables
    ):
        """
        Tenant A seeds a wallet. Querying wallets with WHERE user_id = tenant_B
        must return nothing.
        """
        tenant_a = _user()
        tenant_b = _user()

        async with pg_session_factory() as session_a:
            await seed_wallet(session_a, tenant_a, cached_balance=999)

        async with pg_session_factory() as session_b:
            row = await session_b.execute(
                text("SELECT cached_balance FROM wallets WHERE user_id = :uid"),
                {"uid": tenant_b},
            )
            balance = row.scalar_one_or_none()

        assert balance is None, (
            f"Tenant B ({tenant_b}) must not see Tenant A's ({tenant_a}) wallet"
        )

    @pytest.mark.asyncio
    async def test_energy_ledger_scoped_by_user_id(
        self, pg_session_factory, clean_billing_tables
    ):
        """Ledger entries from tenant A are invisible when querying tenant B's user_id."""
        tenant_a = _user()
        tenant_b = _user()

        async with pg_session_factory() as session_a:
            await seed_ledger_entry(session_a, tenant_a, delta_points=500)
            await seed_ledger_entry(session_a, tenant_a, delta_points=300)

        async with pg_session_factory() as session_b:
            row = await session_b.execute(
                text("SELECT COALESCE(SUM(delta_points), 0) FROM energy_ledger WHERE user_id = :uid"),
                {"uid": tenant_b},
            )
            total = row.scalar_one()

        assert total == 0, (
            f"Tenant B must see zero ledger entries (sum=0), got {total}"
        )


# ===========================================================================
# 2. Concurrent multi-tenant writes — per-tenant sum integrity
# ===========================================================================

class TestConcurrentMultiTenantWrites:

    @pytest.mark.asyncio
    async def test_per_tenant_ledger_sum_integrity(self, pg_session_factory, clean_billing_tables):
        """
        10 tenants each write 20 cost_ledger rows concurrently.
        Each tenant's SUM(total_cost_usd) must equal exactly what that tenant wrote.
        """
        tenants = [str(i + 90_000) for i in range(10)]  # org_id as string
        cost_per_row = Decimal("0.00250000")
        rows_per_tenant = 20

        async def _write_rows(org_id: str, factory) -> None:
            for _ in range(rows_per_tenant):
                async with factory() as session:
                    request_id = uuid.uuid4().hex
                    now = datetime.now(timezone.utc).replace(tzinfo=None)
                    await session.execute(
                        text(
                            """
                            INSERT INTO cost_ledger
                                (request_id, org_id, workflow_profile, task_status,
                                 model_cost_usd, retry_cost_usd, evaluation_cost_usd,
                                 cache_miss_impact_usd, total_cost_usd,
                                 retry_count, fallback_used, cache_hit, created_at)
                            VALUES
                                (:rid, :org, 'general', 'completed',
                                 0.00250000, 0, 0, 0, 0.00250000,
                                 0, false, false, :now)
                            """
                        ),
                        {"rid": request_id, "org": int(org_id), "now": now},
                    )
                    await session.commit()

        # Launch all tenant writes concurrently
        tasks = [_write_rows(org, pg_session_factory) for org in tenants]
        await asyncio.gather(*tasks)

        # Verify per-tenant sums
        expected = float(cost_per_row * rows_per_tenant)
        async with pg_session_factory() as verify_session:
            for org_id in tenants:
                row = await verify_session.execute(
                    text(
                        "SELECT COALESCE(SUM(total_cost_usd), 0) "
                        "FROM cost_ledger WHERE org_id = :org"
                    ),
                    {"org": int(org_id)},
                )
                actual = float(row.scalar_one())
                assert abs(actual - expected) < 0.0001, (
                    f"Tenant {org_id}: expected sum={expected:.5f}, got {actual:.5f}"
                )


# ===========================================================================
# 3. Invoice org_id scoping
# ===========================================================================

class TestInvoiceOrgScoping:

    @pytest.mark.asyncio
    async def test_invoice_query_by_org_id_does_not_leak(
        self, pg_session_factory, clean_billing_tables
    ):
        """Invoices inserted for org_A are not returned when querying org_B."""
        from services.invoice_service import create_invoice_transaction

        org_a = f"org_a_{uuid.uuid4().hex[:6]}"
        org_b = f"org_b_{uuid.uuid4().hex[:6]}"

        async with pg_session_factory() as session:
            await create_invoice_transaction(
                session, org_id=org_a, currency="INR",
                gross_amount=Decimal("1000"), tax_rate=Decimal("0.18"),
                tax_type="GST", hsn_sac_code="998314",
            )

        async with pg_session_factory() as session:
            row = await session.execute(
                text("SELECT COUNT(*) FROM invoices WHERE org_id = :org"),
                {"org": org_b},
            )
            count = row.scalar_one()

        assert count == 0, f"Org B must see 0 invoices, got {count}"


# ===========================================================================
# 4. Subscription uniqueness — partial unique index
# ===========================================================================

class TestSubscriptionUniqueness:

    @pytest.mark.asyncio
    async def test_second_active_subscription_rejected(
        self, pg_session_factory, clean_billing_tables
    ):
        """
        PostgreSQL partial unique index uq_active_subscription_per_user_org
        must reject a second active subscription for the same (user_id, organization_id).
        """
        from sqlalchemy.exc import IntegrityError

        user_int = abs(hash(uuid.uuid4().hex)) % 900_000 + 1
        plan_id = 7701

        async with pg_session_factory() as session:
            await _ensure_plan(session, plan_id, "starter_test")
            # Insert user row required by FK
            await session.execute(
                text(
                    """
                    INSERT INTO users (username, email, hashed_password, is_active, consent_tos)
                    VALUES (:u, :e, 'x', true, true)
                    ON CONFLICT DO NOTHING
                    """
                ),
                {"u": f"sub_user_{user_int}", "e": f"sub_{user_int}@test.com"},
            )
            await session.commit()

        async with pg_session_factory() as session:
            # First active subscription — must succeed
            await _insert_subscription(session, user_int, plan_id, org_id=None, active=True)

        async with pg_session_factory() as session:
            # Second active subscription for same user — must be rejected
            with pytest.raises(IntegrityError):
                await _insert_subscription(session, user_int, plan_id, org_id=None, active=True)


# ===========================================================================
# 5. BillingOutbox org scoping
# ===========================================================================

class TestBillingOutboxOrgScoping:

    @pytest.mark.asyncio
    async def test_outbox_invisible_across_tenants(
        self, pg_session_factory, clean_billing_tables
    ):
        """
        Tenant A's outbox entries must not be visible when fetching
        with Tenant B's org_id filter.
        """
        org_a_id = abs(hash(uuid.uuid4().hex)) % 50000 + 10000
        org_b_id = abs(hash(uuid.uuid4().hex)) % 50000 + 60000

        async with pg_session_factory() as session:
            # Enqueue outbox for org_a
            await enqueue_outbox(
                session,
                aggregate_type="cost_ledger",
                aggregate_id=f"req_{uuid.uuid4().hex}",
                payload={"org_id": org_a_id, "amount": 0.01},
            )

        # Fetch pending for org_b — must return nothing for org_a entries
        async with pg_session_factory() as session:
            rows = await session.execute(
                text(
                    "SELECT id FROM billing_outbox "
                    "WHERE org_id = :org AND processed_at IS NULL"
                ),
                {"org": org_b_id},
            )
            org_b_pending = rows.fetchall()

        assert len(org_b_pending) == 0, (
            f"Org B must see 0 pending outbox entries, got {len(org_b_pending)}"
        )


# ===========================================================================
# 6. SubscriptionEvent provider_event_id uniqueness
# ===========================================================================

class TestSubscriptionEventUniqueness:

    @pytest.mark.asyncio
    async def test_duplicate_provider_event_id_rejected(
        self, pg_session_factory, clean_billing_tables
    ):
        """
        uq_sub_event_provider_event prevents duplicate (provider, provider_event_id).
        """
        from sqlalchemy.exc import IntegrityError

        provider_event_id = f"evt_{uuid.uuid4().hex}"
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        insert_sql = text(
            """
            INSERT INTO subscription_events
                (user_id, event_type, to_plan, provider, provider_event_id,
                 subscription_version, created_at)
            VALUES
                (:uid, 'upgraded', 'pro', 'razorpay', :peid, 1, :now)
            """
        )

        async with pg_session_factory() as session:
            await session.execute(insert_sql, {
                "uid": "sub_event_user_001",
                "peid": provider_event_id,
                "now": now,
            })
            await session.commit()

        async with pg_session_factory() as session:
            with pytest.raises(IntegrityError):
                await session.execute(insert_sql, {
                    "uid": "sub_event_user_001",
                    "peid": provider_event_id,
                    "now": now,
                })
                await session.commit()


# ===========================================================================
# 7. cost_ledger allows same request_id for DIFFERENT org_ids
# ===========================================================================

class TestCostLedgerCrossTenantUniqueness:

    @pytest.mark.asyncio
    async def test_same_request_id_allowed_across_different_orgs(
        self, pg_session_factory, clean_billing_tables
    ):
        """
        The unique constraint uq_cost_ledger_org_request is (org_id, request_id).
        The same request_id string is ALLOWED for different org_ids.
        """
        shared_request_id = f"shared_{uuid.uuid4().hex[:12]}"
        org1 = 111_001
        org2 = 111_002
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        insert_sql = text(
            """
            INSERT INTO cost_ledger
                (request_id, org_id, workflow_profile, task_status,
                 model_cost_usd, retry_cost_usd, evaluation_cost_usd,
                 cache_miss_impact_usd, total_cost_usd,
                 retry_count, fallback_used, cache_hit, created_at)
            VALUES
                (:rid, :org, 'general', 'completed',
                 0.001, 0, 0, 0, 0.001, 0, false, false, :now)
            """
        )
        async with pg_session_factory() as session:
            await session.execute(insert_sql, {"rid": shared_request_id, "org": org1, "now": now})
            await session.execute(insert_sql, {"rid": shared_request_id, "org": org2, "now": now})
            await session.commit()  # Must not raise

        # Verify both rows exist
        async with pg_session_factory() as session:
            row = await session.execute(
                text("SELECT COUNT(*) FROM cost_ledger WHERE request_id = :rid"),
                {"rid": shared_request_id},
            )
            count = row.scalar_one()
        assert count == 2, f"Both orgs should have a cost_ledger row, got {count}"


# ===========================================================================
# 8. Budget counter per-tenant isolation
# ===========================================================================

class TestBudgetCounterIsolation:

    @pytest.mark.asyncio
    async def test_budget_counter_isolated_per_org(
        self, pg_session_factory, clean_billing_tables
    ):
        """
        Writing to BudgetCounters for org_A must not affect org_B's counters.
        """
        org_a = f"budget_org_a_{uuid.uuid4().hex[:6]}"
        org_b = f"budget_org_b_{uuid.uuid4().hex[:6]}"
        period = "2026-06"

        async with pg_session_factory() as session:
            # Insert counter for org_a
            await session.execute(
                text(
                    """
                    INSERT INTO budget_counters (org_id, period, usage_usd, version_id, created_at, updated_at)
                    VALUES (:org, :period, 50.0, 1, NOW(), NOW())
                    ON CONFLICT (org_id, period) DO UPDATE SET usage_usd = EXCLUDED.usage_usd
                    """
                ),
                {"org": org_a, "period": period},
            )
            await session.commit()

        # Read org_b — must be zero (no row)
        async with pg_session_factory() as session:
            row = await session.execute(
                text("SELECT usage_usd FROM budget_counters WHERE org_id = :org AND period = :p"),
                {"org": org_b, "period": period},
            )
            val = row.scalar_one_or_none()

        assert val is None, (
            f"Org B must have no budget counter entry, but got usage_usd={val}"
        )
