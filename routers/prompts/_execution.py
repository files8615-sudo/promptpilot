"""Core prompt execution orchestrator for the prompts router."""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import asdict
from typing import Any, Optional

from fastapi import BackgroundTasks, HTTPException
from services.observability import get_or_create_counter
from main import PromptRequest, PromptSuggestionAgent
from services.analyzer import HeuristicPromptAnalyzer
from services.cache_service import PromptCacheService
from services.request_executor import ExecutionResult, get_request_executor
from services.trust_assurance import build_trust_assurance
from services.workflow_roi import build_roi_audit

import shared_state

from ._input import (
    MAX_OUTPUT_LENGTH,
    _allow_openai_enhancer,
    _coerce_model_for_mode,
    _normalize_target_mode,
    _prompt_request_cache_payload,
)
from ._admission import (
    AGENT_RUN_TIMEOUT_SECONDS,
    DEDUP_HIT_TOTAL,
    _get_system_load_tier,
    _release_inflight,
    _try_claim_inflight,
)
from ._billing import _persist_prompt_result
from ._response import (
    _attach_trust_assurance_fields,
    _build_unified_analysis_response,
    _execution_result_to_payload,
    _persist_observability_trace,
)

logger = logging.getLogger(__name__)

LLM_COST_USD = get_or_create_counter("llm_cost_usd_total_legacy", "Cumulative LLM cost in USD", ["provider", "model"])

r = shared_state.redis_client


async def _run_prompt_analysis(
    prompt_request: PromptRequest,
    user_id: Optional[str] = None,
    priority: str = "normal",
    trace_id: Optional[str] = None,
    billing_user_id: Optional[int] = None,
    organization_id: Optional[int] = None,
    tenant_key: Optional[str] = None,
    background_tasks: Optional[BackgroundTasks] = None,
) -> dict[str, Any]:
    if len((prompt_request.raw_prompt or "").strip()) < 3:
        raise HTTPException(status_code=422, detail="prompt must be at least 3 characters")

    load_tier = await _get_system_load_tier()
    if load_tier == "overloaded":
        raise HTTPException(status_code=429, detail="System processing capacity exceeded. Please retry later.")
    if load_tier == "degraded" and priority != "high":
        # High-priority (Pro/Business) users keep their requested mode even under pressure.
        prompt_request.target_mode = "fast"
        _coerce_model_for_mode(prompt_request)

    # ── Pre-admission cost gate ───────────────────────────────
    uid = str(user_id) if user_id else "default_user"

    # ── Dynamic Cost-Optimizer Middleware ──────────────────────
    from services.router import intercept_and_optimize_route
    await intercept_and_optimize_route(prompt_request, uid)

    if organization_id is None:
        organization_id = getattr(prompt_request, "organization_id", None)


    # ── Privacy: Honour per-user prompt cache opt-in (GDPR Article 7) ──────────
    if billing_user_id is not None and not prompt_request.bypass_cache:
        try:
            from database.models import AsyncSessionLocal, User
            from sqlalchemy import select as _select
            async with AsyncSessionLocal() as _priv_db:
                _u = await _priv_db.execute(_select(User).filter_by(id=billing_user_id))
                _user_row = _u.scalars().first()
                if _user_row is not None and not _user_row.prompt_cache_opt_in:
                    prompt_request.bypass_cache = True
                    logger.info(
                        "Cache bypass enforced for billing_user_id=%s (prompt_cache_opt_in=False)",
                        billing_user_id,
                    )
        except Exception as _priv_err:
            logger.warning("Privacy DB lookup failed, defaulting to cache-enabled: %s", _priv_err)

    # ── In-flight dedup ──────────────────────────────────────────────────
    cache_key: Optional[str] = None
    if organization_id is not None and not prompt_request.bypass_cache:
        cache_key = PromptCacheService._generate_key(
            prompt_request.raw_prompt,
            target_mode=prompt_request.target_mode,
            org_id=organization_id,
        )

    claimed = True
    if cache_key:
        claimed = await _try_claim_inflight(cache_key, job_lifetime=int(AGENT_RUN_TIMEOUT_SECONDS) + 15)
    if cache_key and not claimed:
        # Identical request already running -- wait via PubSub instead of active polling
        DEDUP_HIT_TOTAL.inc()
        logger.info("DEDUP_HIT: joining inflight (PubSub wait) for cache_key=%s", cache_key[:32])
        r_client = shared_state.redis_client
        if r_client:
            pubsub = r_client.pubsub()
            try:
                await pubsub.subscribe(f"channel:result:{cache_key}")
                
                async def _wait_for_msg():
                    async for message in pubsub.listen():
                        if message['type'] == 'message':
                            return True
                
                try:
                    await asyncio.wait_for(_wait_for_msg(), timeout=AGENT_RUN_TIMEOUT_SECONDS)
                except asyncio.TimeoutError:
                    raise HTTPException(status_code=503, detail="Duplicate request timed out waiting for in-flight result.")
            finally:
                await pubsub.unsubscribe(f"channel:result:{cache_key}")
                close_fn = getattr(pubsub, "aclose", None) or getattr(pubsub, "close", None)
                if close_fn:
                    await close_fn()
                
            # Job finished and signaled us, check cache
            result_data = await PromptCacheService.get_cached_analysis(
                prompt_request.raw_prompt,
                target_mode=prompt_request.target_mode,
                org_id=organization_id,
            )
            if result_data:
                return result_data
            # If cache is mysteriously empty, fall through and re-run rather than failing.

    try:
        from services.privacy import PromptMasker
        # Apply PII masking if requested or enforced globally
        if getattr(prompt_request, "mask_pii", False) or os.getenv("ENFORCE_PROMPT_MASKING", "0") == "1":
            prompt_request.raw_prompt = PromptMasker.mask_pii(prompt_request.raw_prompt)

        from services.compressor import ContextCompressor
        prompt_request.raw_prompt = ContextCompressor.compress_if_needed(prompt_request.raw_prompt)

        executor = get_request_executor()
        effective_trace_id = trace_id or f"prompt-{int(time.time() * 1000)}"
        # High-priority requests get 50 % more wall-clock time before timeout.
        run_timeout = AGENT_RUN_TIMEOUT_SECONDS * (1.5 if priority == "high" else 1.0)
        execution_result: Optional[ExecutionResult] = None
        try:
            execution_result = await asyncio.wait_for(
                executor.execute(
                    prompt_request=prompt_request,
                    user_id=user_id,
                    trace_id=effective_trace_id,
                ),
                timeout=run_timeout,
            )
            result_data = _execution_result_to_payload(prompt_request, execution_result)
        except asyncio.TimeoutError as exc:
            raise HTTPException(status_code=504, detail="Prompt analysis timed out") from exc
        except HTTPException:
            raise
        except Exception as exec_err:
            logger.exception("Prompt analysis failed in RequestExecutor: %s", exec_err)
            raise HTTPException(status_code=500, detail="Prompt analysis failed. Please try again.") from exec_err
        result_data = _build_unified_analysis_response(result_data)
        best_prompt = result_data.get("best_prompt", "")

        # ── Output validation guard ──────────────────────────────
        if not best_prompt or len(best_prompt.strip()) < 20:
            logger.warning("Low quality output detected - raising error")
            raise ValueError("Low quality output")

        if len(best_prompt) > MAX_OUTPUT_LENGTH:
            logger.warning("Output exceeds MAX_OUTPUT_LENGTH - truncating")
            best_prompt = best_prompt[:MAX_OUTPUT_LENGTH]
            result_data["best_prompt"] = best_prompt
            result_data["optimized_prompt"] = best_prompt
            result_data["_output_warning"] = f"Output truncated to {MAX_OUTPUT_LENGTH} chars."

        # ── Track cost in Prometheus ──────────────────────────────
        cost_est = result_data.get("cost_estimate") or {}
        cost_usd = float(cost_est.get("estimated_cost_usd") or cost_est.get("service_usage", {}).get("cost_usd") or 0)
        if cost_usd > 0:
            provider = result_data.get("model_info", {}).get("provider", "unknown")
            model = result_data.get("model_info", {}).get("model", "unknown")
            LLM_COST_USD.labels(provider=provider, model=model).inc(cost_usd)

        if execution_result is not None:
            # ── Measured Eval Pipeline (background) ────────────────
            try:
                from services.measured_eval import enrich_roi_audit_with_measured_eval
                roi_audit_raw = result_data.get("roi_audit") or {}
                if roi_audit_raw and best_prompt:
                    async def _bg_measured_eval(
                        _roi_audit, _baseline, _optimized, _context, _trace_id, _user_id
                    ):
                        try:
                            enriched = await enrich_roi_audit_with_measured_eval(
                                roi_audit=_roi_audit,
                                baseline_prompt=_baseline,
                                optimized_prompt=_optimized,
                                task_context=_context,
                                optimized_output=_optimized,
                            )
                            # Patch the persisted trace in Redis with measured scores
                            try:
                                from services.redis_client_wrapper import get_redis_wrapper
                                import json as _json
                                wrapper = get_redis_wrapper()
                                key = f"trace:{_trace_id}"
                                raw = await wrapper.execute(
                                    lambda r: r.get(key), fallback_value=None, label="bg_trace_get"
                                )
                                if raw:
                                    trace_data = _json.loads(raw if isinstance(raw, str) else raw.decode())
                                    trace_data["roi_audit"] = enriched
                                    await wrapper.execute(
                                        lambda r: r.setex(key, 86400, _json.dumps(trace_data)),
                                        fallback_value=None, label="bg_trace_patch"
                                    )
                                    logger.debug("Background measured eval patched trace %s", _trace_id)
                            except Exception as _patch_err:
                                logger.debug("Background trace patch failed: %s", _patch_err)
                        except Exception as _bg_err:
                            logger.debug("Background measured eval failed: %s", _bg_err)

                    trace_id_for_bg = str(
                        (roi_audit_raw.get("trust_signals") or {}).get("trace_id", "")
                    )
                    task_context = str(
                        (roi_audit_raw.get("workflow_profile") or {}).get("one_liner", "")
                        or prompt_request.target_mode
                        or "general prompt optimization"
                    )
                    asyncio.create_task(
                        _bg_measured_eval(
                            dict(roi_audit_raw), prompt_request.raw_prompt,
                            best_prompt, task_context, trace_id_for_bg,
                            str(user_id) if user_id is not None else None,
                        )
                    )
            except Exception as _meval_err:
                logger.debug("Measured eval scheduling skipped: %s", _meval_err)

            trust_assurance = await build_trust_assurance(
                prompt_request=prompt_request,
                roi_audit=result_data.get("roi_audit") or {},
                user_id=str(user_id) if user_id is not None else None,
                org_id=organization_id,
            )
            _attach_trust_assurance_fields(result_data, trust_assurance)
            await _persist_observability_trace(
                prompt_request,
                execution_result,
                user_id=user_id,
                org_id=organization_id,
                roi_audit=result_data.get("roi_audit"),
                trust_assurance=result_data.get("trust_assurance"),
            )

        if background_tasks is not None and billing_user_id is not None:
            request_data = _prompt_request_cache_payload(prompt_request)
            background_tasks.add_task(
                _persist_prompt_result,
                request_data,
                result_data,
                billing_user_id,
                organization_id,
                tenant_key,
            )

        # Eagerly cache so dedup waiters can pick up the result immediately
        if not prompt_request.bypass_cache and organization_id is not None:
            await PromptCacheService.set_cached_analysis(
                prompt_request.raw_prompt,
                result_data,
                target_mode=prompt_request.target_mode,
                org_id=organization_id,
            )

        workflow_profile_id = ((result_data.get("workflow_profile") or {}).get("id") or "general")
        roi_trust = (result_data.get("roi_audit") or {}).get("trust_signals") or {}
        # Cost ledger insertion is now handled synchronously and atomically in consume_prompt

        return result_data
    finally:
        if cache_key:
            await _release_inflight(cache_key)
