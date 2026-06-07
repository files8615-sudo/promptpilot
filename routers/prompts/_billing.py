"""Billing persistence and cost recording helpers for the prompts router."""
from __future__ import annotations

import logging
from typing import Any, Optional

from database.service import DatabaseService
from governance_service import GovernanceService
from services.cost_ledger_service import CostLedgerEntry, CostLedgerService
from services.tenant_context import TenantContext, bind_db_tenant_context

from ._input import _estimate_tokens

logger = logging.getLogger(__name__)


async def _record_prompt_usage(
    request_data: dict[str, Any],
    result_data: dict[str, Any],
    user_id: Optional[int],
    organization_id: Optional[int] = None,
) -> None:
    logger.info("ENTERED _record_prompt_usage. user_id=%s, request_id=%s", user_id, request_data.get("request_id"))
    if user_id is None:
        logger.info("_record_prompt_usage returning early because user_id is None")
        return

    from database.models import AsyncSessionLocal

    cost_estimate = result_data.get("cost_estimate", {}) or {}
    service_usage = cost_estimate.get("service_usage") or {}
    if isinstance(service_usage, dict) and service_usage:
        # Prefer the service-side (billing-grade) accounting when available.
        prompt_tokens = int(service_usage.get("prompt_tokens") or 0)
        output_tokens = int(service_usage.get("completion_tokens") or 0)
        cost_inr = float(service_usage.get("cost_inr") or 0.0)
    else:
        source_prompt = request_data.get("prompt") or request_data.get("raw_prompt", "")
        optimized_prompt = result_data.get("optimized_prompt") or result_data.get("best_prompt", "")
        prompt_tokens = int(cost_estimate.get("estimated_input_tokens") or _estimate_tokens(source_prompt))
        output_tokens = int(cost_estimate.get("estimated_output_tokens") or _estimate_tokens(optimized_prompt))
        cost_inr = float(cost_estimate.get("estimated_cost_inr") or 0.0)

    request_id = request_data.get("request_id") or result_data.get("request_id")
    trace_id = result_data.get("trace_id")

    async with AsyncSessionLocal() as db:
        try:
            governance = GovernanceService(db)
            workflow_profile = (result_data.get("workflow_profile") or {}).get("id") or "general"
            cache_hit = result_data.get("cache_hit", False)
            await governance.finalize_cost(
                request_id=request_id,
                user_id=user_id,
                prompt_tokens=prompt_tokens,
                output_tokens=output_tokens,
                cost_inr=cost_inr,
                organization_id=organization_id,
                trace_id=trace_id,
                task_status="success",
                workflow_profile=workflow_profile,
                cache_hit=cache_hit,
            )
            # finalize_cost commits atomically -- no extra commit needed
        except Exception as exc:
            logger.warning("Failed to record prompt usage for user %s: %s", user_id, exc)
            await db.rollback()


async def _persist_prompt_result(
    request_data: dict[str, Any],
    result_data: dict[str, Any],
    user_id: Optional[int],
    organization_id: Optional[int],
    tenant_key: Optional[str],
) -> None:
    try:
        logger.info("ABOUT TO SAVE ANALYSIS")
        await save_analysis_to_db(request_data, result_data, user_id, tenant_key)
        logger.info("ABOUT TO RECORD PROMPT USAGE")
        await _record_prompt_usage(request_data, result_data, user_id, organization_id)
        logger.info("FINISHED RECORD PROMPT USAGE")
    except Exception as exc:
        logger.warning("Background prompt persistence failed: %s", exc)
        import traceback
        logger.warning(traceback.format_exc())


async def _persist_cost_ledger_entry(
    *,
    request_id: str,
    trace_id: Optional[str],
    user_id: Optional[int],
    org_id: Optional[int],
    workflow_profile: Optional[str],
    task_status: str,
    model_cost_usd: float,
    retry_cost_usd: float,
    evaluation_cost_usd: float,
    cache_hit: bool,
    fallback_used: bool,
    retry_count: int = 0,
    failure_reason: Optional[str] = None,
) -> None:
    if org_id is None:
        return
    from database.models import AsyncSessionLocal

    # P1-3: FINANCIAL INTEGRITY -- cache hits must have ZERO cost across all fields.
    # A cache hit means no LLM call was made -> no cost was incurred.
    # Zeroing only cache_miss_impact_usd while leaving model_cost_usd positive
    # creates billing leakage (user is charged for work that wasn't done).
    if cache_hit:
        model_cost_usd = 0.0
        retry_cost_usd = 0.0
        evaluation_cost_usd = 0.0
        cache_miss_impact_usd = 0.0
        total_cost_usd = 0.0
    else:
        cache_miss_impact_usd = max(0.0, float(model_cost_usd or 0.0))
        total_cost_usd = max(0.0, float(model_cost_usd or 0.0)) + max(0.0, float(retry_cost_usd or 0.0)) + max(
            0.0, float(evaluation_cost_usd or 0.0)
        )
    async with AsyncSessionLocal() as db:
        await bind_db_tenant_context(
            db,
            tenant=TenantContext(
                subject=f"user:{user_id or 0}",
                user_id=int(user_id or 0),
                org_id=int(org_id),
                role="system",
            ),
        )
        service = CostLedgerService(db)
        await service.record(
            CostLedgerEntry(
                request_id=request_id,
                trace_id=trace_id,
                user_id=user_id,
                organization_id=org_id,
                org_id=int(org_id),
                workflow_profile=workflow_profile or "general",
                task_status=task_status,
                model_cost_usd=model_cost_usd,
                retry_cost_usd=retry_cost_usd,
                evaluation_cost_usd=evaluation_cost_usd,
                cache_miss_impact_usd=cache_miss_impact_usd,
                total_cost_usd=total_cost_usd,
                retry_count=retry_count,
                fallback_used=fallback_used,
                cache_hit=cache_hit,
                failure_reason=failure_reason,
                cost_breakdown={
                    "model_cost_usd": model_cost_usd,
                    "retry_cost_usd": retry_cost_usd,
                    "evaluation_cost_usd": evaluation_cost_usd,
                    "cache_miss_impact_usd": cache_miss_impact_usd,
                    "total_cost_usd": total_cost_usd,
                },
            )
        )


async def save_analysis_to_db(
    request_data: dict[str, Any],
    result_data: dict[str, Any],
    user_id: Optional[int] = None,
    tenant_key: Optional[str] = None,
) -> None:
    from database.models import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        try:
            db_service = DatabaseService(db)
            await db_service.save_prompt_analysis(request_data, result_data, user_id, tenant_key)
            logger.info("Analysis saved to database for user_id: %s", user_id)
        except Exception as exc:
            logger.error("Failed to save analysis to database: %s", exc)
            await db.rollback()
            raise
