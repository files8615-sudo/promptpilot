import asyncio

import pytest
from sqlalchemy import func, select

from database.models import AsyncSessionLocal, CostLedger, Organization, Plan, Subscription, User
from governance_service import GovernanceService


@pytest.mark.asyncio
async def test_100_concurrent_same_request_reserves_once(db_service):
    async with AsyncSessionLocal() as db:
        plan = Plan(code="concurrency", name="Concurrency", monthly_prompt_limit=1000, active=True)
        user = User(username="billing_user", email="billing@example.com", hashed_password="x")
        db.add_all([plan, user])
        await db.commit()
        await db.refresh(user)

        org = Organization(name="Billing Org", owner_user_id=user.id)
        db.add(org)
        await db.commit()
        await db.refresh(org)

        sub = Subscription(
            user_id=user.id,
            organization_id=org.id,
            org_id=org.id,
            plan_id=plan.id,
            active=True,
            quota_used=0,
        )
        db.add(sub)
        await db.commit()
        user_id = user.id
        org_id = org.id

    async def reserve_once() -> None:
        async with AsyncSessionLocal() as db:
            try:
                await GovernanceService(db).reserve_cost(
                    request_id="same-paid-request",
                    user_id=user_id,
                    organization_id=org_id,
                )
            except Exception:
                pass  # IntegrityError / pool exhaustion is expected for duplicates

    await asyncio.gather(*(reserve_once() for _ in range(100)))

    async with AsyncSessionLocal() as db:
        ledger_count = await db.scalar(
            select(func.count(CostLedger.id)).filter(
                CostLedger.org_id == org_id,
                CostLedger.request_id == "same-paid-request",
            )
        )
        sub = (
            await db.execute(
                select(Subscription).filter(
                    Subscription.user_id == user_id,
                    Subscription.organization_id == org_id,
                    Subscription.active == True,
                )
            )
        ).scalars().one()

    assert ledger_count == 1
    assert sub.quota_used == 1


@pytest.mark.asyncio
async def test_billing_reservation_does_not_require_redis(db_service):
    async with AsyncSessionLocal() as db:
        plan = Plan(code="redis-down", name="Redis Down", monthly_prompt_limit=10, active=True)
        user = User(username="redis_down_user", email="redis-down@example.com", hashed_password="x")
        db.add_all([plan, user])
        await db.commit()
        await db.refresh(user)
        sub = Subscription(user_id=user.id, plan_id=plan.id, active=True, quota_used=0)
        db.add(sub)
        await db.commit()

        ledger = await GovernanceService(db).reserve_cost(
            request_id="redis-down-request",
            user_id=user.id,
        )

    assert ledger.request_id == "redis-down-request"
    assert ledger.task_status == "reserved"
