"""Prompts router -- decomposed from the original monolithic prompts.py.

This package re-exports `router` and all public symbols that external code imports
from `routers.prompts`, so all existing import paths continue to work:

    from routers.prompts import router
    from routers.prompts import _build_prompt_request_from_analysis_request
    from routers.prompts import _run_prompt_analysis
"""
from __future__ import annotations

from dataclasses import asdict
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

from services.auth_service import get_current_user_optional, get_current_user_required
from services.request_executor import get_request_executor
from shared_state import PromptAnalysisRequest, SuggestPromptsRequest, enforce_rate_limit, get_tenant_key

# ── Re-export submodule symbols for backward compat ─────────────
from ._input import (
    _allow_loadtest_bypass,
    _build_prompt_request_from_analysis_request,
    _build_prompt_request_from_suggest_request,
    _coerce_model_for_mode,
    _normalize_target_mode,
)
from ._admission import _get_system_load_tier
from ._execution import _run_prompt_analysis
from ._loadtest import _build_fast_loadtest_result, _build_live_suggestions, _lightweight_trust_proxy_task
from ._websocket import websocket_inline_optimize
from ._billing import save_analysis_to_db

# Re-export enqueue_job so test monkeypatching works (tests setattr on this module)
from services.task_queue import enqueue_job  # noqa: F401
from services.task_store import get_job_state  # noqa: F401

# ── Router ──────────────────────────────────────────────────────
router = APIRouter(tags=["Prompts"])


@router.websocket("/ws/inline-optimize")
async def _ws_inline_optimize_endpoint(websocket):
    await websocket_inline_optimize(websocket)


@router.post("/analyze-prompt")
async def analyze_prompt(
    request: PromptAnalysisRequest,
    http_request: Request,
    background_tasks: BackgroundTasks,
    current_user: Optional[str] = Depends(get_current_user_optional),
):
    if current_user is None:
        client_host = http_request.client.host if http_request.client else "unknown"
        current_user = f"guest:{client_host}"

    loadtest_bypass = _allow_loadtest_bypass(http_request)

    prompt_request = _build_prompt_request_from_analysis_request(request)
    from services.policy_engine import ExecutionPolicyEngine
    payload_dict = asdict(prompt_request)
    ExecutionPolicyEngine.normalize_and_coerce_mode(payload_dict)
    prompt_request.target_mode = payload_dict["target_mode"]
    prompt_request.model_provider = payload_dict.get("model_provider", prompt_request.model_provider)
    prompt_request.model_name = payload_dict.get("model_name", prompt_request.model_name)

    if loadtest_bypass:
        prompt_request.traffic_type = "load_test_bypass"
        result_data = _build_fast_loadtest_result(prompt_request)
        background_tasks.add_task(
            _lightweight_trust_proxy_task,
            prompt_request,
            result_data,
            str(current_user),
            request.organization_id,
        )
        return result_data

    await ExecutionPolicyEngine.enforce_rate_limits(http_request, "analyze", limit=30, window_seconds=60)
    
    tenant, local_user_id, priority = await ExecutionPolicyEngine.pre_execution_policy(
        subject=str(current_user),
        payload=payload_dict,
        requested_org_id=request.organization_id,
    )
    prompt_request.target_mode = payload_dict["target_mode"]
    prompt_request.model_provider = payload_dict.get("model_provider", prompt_request.model_provider)
    prompt_request.model_name = payload_dict.get("model_name", prompt_request.model_name)
    prompt_request.request_id = payload_dict.get("request_id", prompt_request.request_id)

    return await _run_prompt_analysis(
        prompt_request,
        user_id=str(current_user),
        priority=priority,
        trace_id=getattr(http_request.state, "trace_id", None),
        billing_user_id=local_user_id,
        organization_id=tenant.org_id,
        tenant_key=get_tenant_key(http_request),
        background_tasks=background_tasks,
    )


@router.post("/suggest-prompts")
async def suggest_prompts(
    request: SuggestPromptsRequest,
    http_request: Request,
    current_user: Optional[str] = Depends(get_current_user_optional),
):
    del current_user

    try:
        if not _allow_loadtest_bypass(http_request):
            await enforce_rate_limit(http_request, "suggest", limit=90, window_seconds=60)

        prompt_request = _build_prompt_request_from_suggest_request(request)
        if len(prompt_request.raw_prompt) < 8:
            return {"suggestions": [], "reason": "input_too_short"}

        load_tier = await _get_system_load_tier()
        if load_tier == "overloaded":
            return {"suggestions": [], "reason": "system_overloaded"}

        return {
            "suggestions": _build_live_suggestions(prompt_request),
            "reason": "ok",
        }
    except HTTPException:
        raise
    except Exception as exc:
        import logging
        logging.getLogger(__name__).error("Error generating suggestions: %s", exc)
        raise HTTPException(status_code=500, detail="Error generating suggestions") from exc
