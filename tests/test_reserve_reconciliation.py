import pytest
import pytest_asyncio
from datetime import datetime, timedelta, timezone

from database.models import Plan, Subscription, CostLedger
from governance_service import GovernanceService
from sqlalchemy import select

@pytest_asyncio.fixture(scope="function")
async def setup_data(db_service):
    user = await db_service.create_user(
        username="recon_user",
        email="recon@example.com",
        password="password123"
    )
    
    plan = Plan(
        code="recon-pro",
        name="Recon Pro",
        monthly_prompt_limit=10,
        price_inr=1000,
        active=True
    )
    db_service.db.add(plan)
    await db_service.db.commit()
    await db_service.db.refresh(plan)

    sub = Subscription(
        user_id=user.id,
        plan_id=plan.id,
        active=True,
        quota_used=0,
    )
    db_service.db.add(sub)
    await db_service.db.commit()
    
    return {"user": user, "plan": plan, "subscription": sub}

@pytest.mark.asyncio
async def test_crash_before_finalize(setup_data, db_service):
    user = setup_data["user"]
    user_id = user.id
    gov = GovernanceService(db_service.db)
    
    # 1. Call reserve_cost
    request_id = "req_crash_123"
    ledger = await gov.reserve_cost(
        request_id=request_id,
        user_id=user_id,
    )
    
    assert ledger.task_status == "reserved"
    
    # Verify quota was deducted by 1
    db_service.db.expire_all()
    sub_result = await db_service.db.execute(
        select(Subscription).filter(Subscription.user_id == user_id)
    )
    sub = sub_result.scalars().first()
    assert sub.quota_used == 1
    
    # 2. Simulate worker crash (do not call finalize_cost)
    # Simulate time passing by updating the created_at to 10 minutes ago
    ledger.created_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10)
    db_service.db.add(ledger)
    await db_service.db.commit()
    
    # 3. Wait for reconciliation (call the reconciliation method)
    # This should find any reserved ledgers older than timeout_minutes and cancel them
    if hasattr(gov, 'reconcile_stuck_reservations'):
        await gov.reconcile_stuck_reservations(timeout_minutes=5)
    
    # Expected: Reservation cancelled and quota restored
    db_service.db.expire_all()
    ledger_result = await db_service.db.execute(
        select(CostLedger).filter(CostLedger.request_id == request_id)
    )
    updated_ledger = ledger_result.scalars().first()
    
    # It should either be deleted or marked as cancelled. cancel_reservation deletes it!
    assert updated_ledger is None, "Ledger should be deleted when cancelled"
    
    # Verify quota was restored
    sub_result2 = await db_service.db.execute(
        select(Subscription).filter(Subscription.user_id == user_id)
    )
    sub2 = sub_result2.scalars().first()
    assert sub2.quota_used == 0

