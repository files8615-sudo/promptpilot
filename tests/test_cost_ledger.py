import pytest

from database.models import AsyncSessionLocal, Base, engine
from services.cost_ledger_service import CostLedgerEntry, CostLedgerService


@pytest.mark.asyncio
async def test_cost_ledger_aggregation_by_user_and_org():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSessionLocal() as db:
        service = CostLedgerService(db)
        await service.record(
            CostLedgerEntry(
                request_id="req-1",
                trace_id="trace-1",
                user_id=11,
                organization_id=101,
                org_id=101,
                workflow_profile="general",
                task_status="success",
                model_cost_usd=1.0,
                retry_cost_usd=0.2,
                evaluation_cost_usd=0.1,
                cache_miss_impact_usd=1.0,
                total_cost_usd=1.3,
                retry_count=1,
                fallback_used=True,
                cache_hit=False,
                failure_reason=None,
                cost_breakdown={},
            )
        )
        await service.record(
            CostLedgerEntry(
                request_id="req-2",
                trace_id="trace-2",
                user_id=11,
                organization_id=101,
                org_id=101,
                workflow_profile="general",
                task_status="failed",
                model_cost_usd=0.5,
                retry_cost_usd=0.0,
                evaluation_cost_usd=0.1,
                cache_miss_impact_usd=0.5,
                total_cost_usd=0.6,
                retry_count=0,
                fallback_used=False,
                cache_hit=False,
                failure_reason="llm_error",
                cost_breakdown={},
            )
        )
        await service.record(
            CostLedgerEntry(
                request_id="req-3",
                trace_id="trace-3",
                user_id=12,
                organization_id=101,
                org_id=101,
                workflow_profile="support_automation",
                task_status="success",
                model_cost_usd=2.0,
                retry_cost_usd=0.0,
                evaluation_cost_usd=0.0,
                cache_miss_impact_usd=0.0,
                total_cost_usd=2.0,
                retry_count=0,
                fallback_used=False,
                cache_hit=True,
                failure_reason=None,
                cost_breakdown={},
            )
        )

        user_rollup = await service.aggregate(org_id=101, user_id=11)
        org_rollup = await service.aggregate(org_id=101, user_id=None)

    assert user_rollup["request_metrics"]["total_requests"] == 2
    assert user_rollup["request_metrics"]["failed_requests"] == 1
    assert user_rollup["request_metrics"]["retry_attempts"] == 1
    assert user_rollup["business_cost_metrics"]["total_cost_usd"] == 1.9
    assert user_rollup["business_cost_metrics"]["cost_per_successful_task_usd"] == 1.9

    assert org_rollup["request_metrics"]["total_requests"] == 3
    assert org_rollup["request_metrics"]["successful_requests"] == 2
    assert org_rollup["business_cost_metrics"]["total_cost_usd"] == 3.9
    assert org_rollup["business_cost_metrics"]["cost_per_successful_task_usd"] == 1.95
