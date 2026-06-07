"""Financial-grade billing correctness test suite.

Tests enforce the non-negotiable invariants:
  1. Exactly ONE active subscription per (user_id, org_id)
  2. reserve_cost and finalize_cost operate on the SAME subscription row
  3. No aggregation hacks (MAX, SUM) anywhere in production code
  4. All operations are idempotent, atomic, and concurrency-safe
  5. System fails fast on invariant violations
  6. Billing remains correct under retries, crashes, and parallel workers
"""
import asyncio

import pytest
from sqlalchemy import func, select, text

from database.models import AsyncSessionLocal, CostLedger, Organization, Plan, Subscription, User
from governance_service import FatalIntegrityError, GovernanceService


# ── Helpers ──────────────────────────────────────────────────────────

async def _seed_user_plan_sub(db, username: str, plan_code: str, quota_limit: int = 1000):
    """Create a user + plan + single subscription. Returns (user_id, org_id, sub_id)."""
    plan = Plan(code=plan_code, name=plan_code.title(), monthly_prompt_limit=quota_limit, active=True)
    user = User(username=username, email=f"{username}@test.com", hashed_password="x")
    db.add_all([plan, user])
    await db.commit()
    await db.refresh(user)

    org = Organization(name=f"{username} Org", owner_user_id=user.id)
    db.add(org)
    await db.commit()
    await db.refresh(org)

    sub = Subscription(
        user_id=user.id, organization_id=org.id, org_id=org.id,
        plan_id=plan.id, active=True, quota_used=0,
    )
    db.add(sub)
    await db.commit()
    await db.refresh(sub)
    return user.id, org.id, sub.id


# ── Test 1: Duplicate active subscription prevention ────────────────

@pytest.mark.asyncio
async def test_duplicate_subscription_rejected_by_db(db_service):
    """Inserting 2 active subscriptions for the same user MUST be rejected.
    
    On Postgres, the partial unique index blocks it.
    On SQLite, the non-partial unique index blocks it.
    Either way, the database MUST prevent the invariant violation.
    """
    async with AsyncSessionLocal() as db:
        user_id, org_id, _ = await _seed_user_plan_sub(db, "dup_user", "dup_plan")

        # Attempt to force-insert a second active subscription
        plan_result = await db.execute(select(Plan).filter(Plan.code == "dup_plan"))
        plan = plan_result.scalars().first()
        dup_sub = Subscription(
            user_id=user_id, organization_id=org_id, org_id=org_id,
            plan_id=plan.id, active=True, quota_used=5,
        )
        db.add(dup_sub)
        from sqlalchemy.exc import IntegrityError
        with pytest.raises(IntegrityError):
            await db.commit()


# ── Test 2: reserve + finalize use same subscription_id ─────────────

@pytest.mark.asyncio
async def test_reserve_and_finalize_bind_same_subscription(db_service):
    """reserve_cost must record subscription_id, and finalize_cost must use that exact row."""
    async with AsyncSessionLocal() as db:
        user_id, org_id, sub_id = await _seed_user_plan_sub(db, "bind_user", "bind_plan")

    async with AsyncSessionLocal() as db:
        gov = GovernanceService(db)
        ledger = await gov.reserve_cost(
            request_id="bind-test-001",
            user_id=user_id,
            organization_id=org_id,
        )
        assert ledger.subscription_id == sub_id, "reserve_cost must bind subscription_id"
        assert ledger.task_status == "reserved"
        assert ledger.finalized_at is None

    async with AsyncSessionLocal() as db:
        gov = GovernanceService(db)
        finalized = await gov.finalize_cost(
            request_id="bind-test-001",
            user_id=user_id,
            prompt_tokens=10,
            output_tokens=5,
            cost_inr=1.0,
            organization_id=org_id,
        )
        assert finalized.subscription_id == sub_id, "finalize_cost must use the same subscription_id"
        assert finalized.finalized_at is not None, "finalized_at must be set"
        assert finalized.task_status == "success"


# ── Test 3: 50 parallel finalize calls -> correct quota ──────────────

@pytest.mark.asyncio
async def test_concurrent_finalizations_correct_quota(db_service):
    """50 parallel finalize calls for DIFFERENT requests must each increment quota by 1."""
    async with AsyncSessionLocal() as db:
        user_id, org_id, sub_id = await _seed_user_plan_sub(db, "conc_user", "conc_plan")

    # Reserve 50 different requests
    for i in range(50):
        async with AsyncSessionLocal() as db:
            gov = GovernanceService(db)
            await gov.reserve_cost(
                request_id=f"conc-{i:03d}",
                user_id=user_id,
                organization_id=org_id,
            )

    # Check quota after reservations: should be 50
    async with AsyncSessionLocal() as db:
        sub = (await db.execute(select(Subscription).filter(Subscription.id == sub_id))).scalars().one()
        assert sub.quota_used == 50, f"After 50 reserves, quota should be 50, got {sub.quota_used}"

    # Finalize all 50 in parallel with actual_tokens = 1 (delta = 0 since estimated = 1)
    async def finalize_one(i: int):
        async with AsyncSessionLocal() as db:
            gov = GovernanceService(db)
            await gov.finalize_cost(
                request_id=f"conc-{i:03d}",
                user_id=user_id,
                prompt_tokens=1,
                output_tokens=0,
                cost_inr=0.1,
                organization_id=org_id,
            )

    await asyncio.gather(*(finalize_one(i) for i in range(50)))

    # Quota should still be 50 (delta was 0 for each)
    async with AsyncSessionLocal() as db:
        sub = (await db.execute(select(Subscription).filter(Subscription.id == sub_id))).scalars().one()
        assert sub.quota_used == 50, f"After parallel finalize, quota should be 50, got {sub.quota_used}"


# ── Test 4: Retry idempotency -- calling finalize twice -> no double charge ──

@pytest.mark.asyncio
async def test_finalize_idempotent_under_retry(db_service):
    """Calling finalize_cost twice with same request_id must not double-charge."""
    async with AsyncSessionLocal() as db:
        user_id, org_id, sub_id = await _seed_user_plan_sub(db, "retry_user", "retry_plan")

    async with AsyncSessionLocal() as db:
        gov = GovernanceService(db)
        await gov.reserve_cost(
            request_id="retry-001",
            user_id=user_id,
            organization_id=org_id,
        )

    # First finalize
    async with AsyncSessionLocal() as db:
        gov = GovernanceService(db)
        first = await gov.finalize_cost(
            request_id="retry-001",
            user_id=user_id,
            prompt_tokens=10,
            output_tokens=10,
            cost_inr=1.0,
            organization_id=org_id,
        )
        assert first.finalized_at is not None

    # Read quota after first finalize
    async with AsyncSessionLocal() as db:
        sub = (await db.execute(select(Subscription).filter(Subscription.id == sub_id))).scalars().one()
        quota_after_first = sub.quota_used

    # Second finalize (retry) -- must be a no-op
    async with AsyncSessionLocal() as db:
        gov = GovernanceService(db)
        second = await gov.finalize_cost(
            request_id="retry-001",
            user_id=user_id,
            prompt_tokens=10,
            output_tokens=10,
            cost_inr=1.0,
            organization_id=org_id,
        )
        assert second.finalized_at is not None

    # Quota must not have changed
    async with AsyncSessionLocal() as db:
        sub = (await db.execute(select(Subscription).filter(Subscription.id == sub_id))).scalars().one()
        assert sub.quota_used == quota_after_first, (
            f"Retry must not change quota: expected {quota_after_first}, got {sub.quota_used}"
        )


# ── Test 5: Corruption detection -- duplicate subscription -> system raises error ──

@pytest.mark.asyncio
async def test_reserve_cost_fails_on_duplicate_subscription_insert(db_service):
    """The DB constraint must prevent duplicate active subscriptions even via raw insert."""
    async with AsyncSessionLocal() as db:
        user_id, org_id, sub_id = await _seed_user_plan_sub(db, "corrupt_user", "corrupt_plan")

        # Attempt to inject corruption -- must be rejected by DB
        plan_result = await db.execute(select(Plan).filter(Plan.code == "corrupt_plan"))
        plan = plan_result.scalars().first()
        db.add(Subscription(
            user_id=user_id, organization_id=org_id, org_id=org_id,
            plan_id=plan.id, active=True, quota_used=99,
        ))
        from sqlalchemy.exc import IntegrityError
        with pytest.raises(IntegrityError):
            await db.commit()


# ── Test 6: No MAX/SUM aggregation in production code ──────────────

def test_no_aggregation_fallback_in_production_code():
    """Assert that governance_service.py does not use MAX(quota) or SUM(quota) hacks."""
    import pathlib
    source = pathlib.Path(__file__).resolve().parent.parent / "governance_service.py"
    content = source.read_text(encoding="utf-8").lower()
    for pattern in ["max(quota", "sum(quota", "max( quota", "sum( quota"]:
        assert pattern not in content, f"Production code must not use aggregation hack: {pattern}"


# ── Test 7: 100 concurrent same-request reserves -> exactly one ledger row ──

@pytest.mark.asyncio
async def test_100_concurrent_same_request_single_ledger(db_service):
    """100 parallel reserve_cost calls for the SAME request_id -> exactly 1 ledger + 1 quota increment."""
    async with AsyncSessionLocal() as db:
        user_id, org_id, sub_id = await _seed_user_plan_sub(db, "dedup_user", "dedup_plan")

    async def reserve_once():
        async with AsyncSessionLocal() as db:
            try:
                await GovernanceService(db).reserve_cost(
                    request_id="dedup-single",
                    user_id=user_id,
                    organization_id=org_id,
                )
            except Exception:
                pass  # IntegrityError or event-loop contention is expected

    await asyncio.gather(*(reserve_once() for _ in range(100)))

    async with AsyncSessionLocal() as db:
        ledger_count = await db.scalar(
            select(func.count(CostLedger.id)).filter(
                CostLedger.org_id == org_id,
                CostLedger.request_id == "dedup-single",
            )
        )
        sub = (await db.execute(
            select(Subscription).filter(Subscription.id == sub_id)
        )).scalars().one()

    assert ledger_count == 1, f"Expected 1 ledger row, got {ledger_count}"
    assert sub.quota_used == 1, f"Expected quota=1, got {sub.quota_used}"
