import pytest
import pytest_asyncio
import uuid
import sys
import os
from sqlalchemy import select

# Add the project root to the Python path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database.models import AsyncSessionLocal, User, Base, engine, Plan, Subscription, CostLedger
from governance_service import GovernanceService

async def _reset_database():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

@pytest_asyncio.fixture(scope="function")
async def gov_service():
    await _reset_database()
    async with AsyncSessionLocal() as db:
        service = GovernanceService(db)
        await service.ensure_default_plan()
        yield service

@pytest.mark.asyncio
class TestTokenMismatch:
    async def test_reserved_less_than_actual(self, gov_service):
        user_id = 1
        request_id = str(uuid.uuid4())
        
        # 1. Setup subscription with known quota
        sub = await gov_service.get_or_create_subscription(user_id)
        sub.quota_used = 2
        await gov_service.db.commit()
        
        # 2. Reserve 5 tokens
        await gov_service.reserve_cost(
            request_id=request_id,
            user_id=user_id,
            estimated_tokens=5
        )
        
        # Verify quota_used is now 7
        await gov_service.db.refresh(sub)
        assert sub.quota_used == 7
        
        # 3. Finalize with 12 tokens (reserved 5 < actual 12)
        # delta = 12 - 5 = 7. New quota_used = 7 + 7 = 14.
        await gov_service.finalize_cost(
            request_id=request_id,
            user_id=user_id,
            prompt_tokens=8,
            output_tokens=4,
            cost_inr=0.0
        )
        
        await gov_service.db.refresh(sub)
        assert sub.quota_used == 14

    async def test_reserved_greater_than_actual(self, gov_service):
        user_id = 1
        request_id = str(uuid.uuid4())
        
        # 1. Setup subscription
        sub = await gov_service.get_or_create_subscription(user_id)
        sub.quota_used = 5
        await gov_service.db.commit()
        
        # 2. Reserve 10 tokens
        await gov_service.reserve_cost(
            request_id=request_id,
            user_id=user_id,
            estimated_tokens=10
        )
        
        await gov_service.db.refresh(sub)
        assert sub.quota_used == 15
        
        # 3. Finalize with 4 tokens (reserved 10 > actual 4)
        # delta = 4 - 10 = -6. New quota_used = 15 - 6 = 9.
        await gov_service.finalize_cost(
            request_id=request_id,
            user_id=user_id,
            prompt_tokens=2,
            output_tokens=2,
            cost_inr=0.0
        )
        
        await gov_service.db.refresh(sub)
        assert sub.quota_used == 9

    async def test_no_double_adjustment_on_retry(self, gov_service):
        user_id = 1
        request_id = str(uuid.uuid4())
        
        sub = await gov_service.get_or_create_subscription(user_id)
        sub.quota_used = 2
        await gov_service.db.commit()
        
        # Reserve 5
        await gov_service.reserve_cost(
            request_id=request_id,
            user_id=user_id,
            estimated_tokens=5
        )
        
        # Finalize first time with 10 tokens (delta +5)
        await gov_service.finalize_cost(
            request_id=request_id,
            user_id=user_id,
            prompt_tokens=6,
            output_tokens=4,
            cost_inr=0.0
        )
        
        await gov_service.db.refresh(sub)
        assert sub.quota_used == 12
        
        # Finalize second time (retry)
        # Should not change quota again
        await gov_service.finalize_cost(
            request_id=request_id,
            user_id=user_id,
            prompt_tokens=6,
            output_tokens=4,
            cost_inr=0.0
        )
        
        await gov_service.db.refresh(sub)
        assert sub.quota_used == 12
