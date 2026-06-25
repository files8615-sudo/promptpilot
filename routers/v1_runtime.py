"""
routers/v1_runtime.py
──────────────────────
Unified /v1 API router serving standard completions, prompt optimization, model list,
usage status, and secure BYOK key storage with envelope encryption.
"""
from __future__ import annotations

import time
import uuid
import secrets
import logging
from dataclasses import asdict
from typing import Any, List, Optional
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, BackgroundTasks
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete

from dependencies import get_db
from services.auth_service import get_current_user_id
from services.plan_enforcement import (
    enforce_plan, resolve_user_plan, record_request_usage,
)
from services.plan_config import get_public_plan, FREE, get_features
from services.energy_ledger import get_energy_ledger
from services.tenant_crypto import get_or_create_user_dek, encrypt_payload, decrypt_payload
from database.models import User, UserProviderKey, WorkspaceMemory, PromptVersion
from services.model_gateway import ModelGateway, ModelGatewayRequest
from services.model_router import get_model_router
from shared_state import PromptAnalysisRequest
from routers.prompts._input import _build_prompt_request_from_analysis_request
from routers.prompts._execution import _run_prompt_analysis
from services.policy_engine import ExecutionPolicyEngine

logger = logging.getLogger(__name__)

router = APIRouter(tags=["v1_runtime"])

# ── Pydantic Request/Response Schemas ──────────────────────────────────────────

class ByokKeyCreateSchema(BaseModel):
    provider_id: str = Field(..., description="Provider identifier, e.g., 'openai', 'anthropic', 'gemini', 'groq'")
    api_key: str = Field(..., description="Cleartext provider API key to encrypt and store")

class ByokKeyResponseSchema(BaseModel):
    provider_id: str
    key_preview: str
    created_at: Any
    updated_at: Any

class KeysListResponseSchema(BaseModel):
    byok_keys: List[ByokKeyResponseSchema]
    platform_api_key: Optional[str] = None

class ChatMessage(BaseModel):
    role: str
    content: str

class ChatCompletionRequest(BaseModel):
    model: str = Field(..., description="Target model name, routing mode (auto, fast, pro, architect), or tier (cheap, mid, high)")
    messages: List[ChatMessage]
    temperature: Optional[float] = 0.2
    max_tokens: Optional[int] = None

# ── Keys Management (BYOK) ──────────────────────────────────────────────────

@router.get("/keys", response_model=KeysListResponseSchema)
async def get_byok_keys(
    db: AsyncSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """Retrieve all BYOK keys (masked) and the user's platform developer API key."""
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Dynamically generate developer API key if missing
    if not user.api_key:
        user.api_key = f"sk-opt-{secrets.token_urlsafe(32)}"
        db.add(user)
        await db.commit()
        await db.refresh(user)

    dek = await get_or_create_user_dek(user, db)
    stmt = select(UserProviderKey).where(UserProviderKey.user_id == user_id)
    res = await db.execute(stmt)
    keys = res.scalars().all()

    byok_list = []
    for k in keys:
        decrypted = decrypt_payload(k.encrypted_key, dek)
        mask = decrypted[:4] + "..." + decrypted[-4:] if len(decrypted) > 8 else "..."
        byok_list.append(
            ByokKeyResponseSchema(
                provider_id=k.provider_id,
                key_preview=mask,
                created_at=k.created_at,
                updated_at=k.updated_at,
            )
        )

    return KeysListResponseSchema(byok_keys=byok_list, platform_api_key=user.api_key)


@router.post("/keys")
async def set_byok_key(
    body: ByokKeyCreateSchema,
    db: AsyncSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """Store or update a provider API key using envelope encryption."""
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    dek = await get_or_create_user_dek(user, db)
    encrypted = encrypt_payload(body.api_key, dek)

    # Standardize provider id
    provider_id = body.provider_id.strip().lower()
    if provider_id == "claude":
        provider_id = "anthropic"
    elif provider_id == "google":
        provider_id = "gemini"

    stmt = select(UserProviderKey).where(
        UserProviderKey.user_id == user_id,
        UserProviderKey.provider_id == provider_id,
    )
    res = await db.execute(stmt)
    existing = res.scalars().first()

    if existing:
        existing.encrypted_key = encrypted
        db.add(existing)
    else:
        new_key = UserProviderKey(
            user_id=user_id,
            provider_id=provider_id,
            encrypted_key=encrypted,
        )
        db.add(new_key)

    await db.commit()
    return {"status": "success", "message": f"API key for '{provider_id}' configured successfully."}


@router.delete("/keys/{provider_id}")
async def delete_byok_key(
    provider_id: str,
    db: AsyncSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """Delete a configured provider key."""
    prov = provider_id.strip().lower()
    if prov == "claude":
        prov = "anthropic"
    elif prov == "google":
        prov = "gemini"

    stmt = delete(UserProviderKey).where(
        UserProviderKey.user_id == user_id,
        UserProviderKey.provider_id == prov,
    )
    await db.execute(stmt)
    await db.commit()
    return {"status": "success", "message": f"API key for '{prov}' deleted successfully."}

# ── Usage & Models ─────────────────────────────────────────────────────────

@router.get("/usage")
async def get_v1_usage(
    db: AsyncSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """Retrieve plan quotas, credit balance, and savings info."""
    plan_code = await resolve_user_plan(str(user_id))
    plan_info = get_public_plan(plan_code)

    from services.usage_tracker import get_usage_tracker
    tracker = get_usage_tracker()
    usage_display = await tracker.get_all_quotas_display(str(user_id), plan_code)

    balance = await get_energy_ledger().get_authoritative_balance(db, str(user_id))

    return {
        "plan": plan_info["code"],
        "plan_name": plan_info["name"],
        "credits_remaining": float(balance),
        "monthly_limit": plan_info["limits"]["monthly_credits"],
        "usage": usage_display,
        "savings_usd": round(usage_display["cost_usd"] * 0.45, 4),
    }


@router.get("/models")
async def list_available_models():
    """List supported models with tiers and performance metadata."""
    # List model metrics and SLO metadata matching the unified system capability
    models_data = [
        {
            "id": "gpt-4o-mini",
            "object": "model",
            "owned_by": "openai",
            "tier": "high",
            "cost_per_1k_tokens": 0.0015,
            "latency_p50_ms": 800,
            "allowed_plans": ["pro", "team"],
        },
        {
            "id": "claude-3-5-haiku-20241022",
            "object": "model",
            "owned_by": "anthropic",
            "tier": "high",
            "cost_per_1k_tokens": 0.0010,
            "latency_p50_ms": 700,
            "allowed_plans": ["pro", "team"],
        },
        {
            "id": "llama-3.3-70b-versatile",
            "object": "model",
            "owned_by": "groq",
            "tier": "mid",
            "cost_per_1k_tokens": 0.0008,
            "latency_p50_ms": 400,
            "allowed_plans": ["pro", "team"],
        },
        {
            "id": "mixtral-8x7b-32768",
            "object": "model",
            "owned_by": "groq",
            "tier": "mid",
            "cost_per_1k_tokens": 0.0006,
            "latency_p50_ms": 350,
            "allowed_plans": ["pro", "team"],
        },
        {
            "id": "llama-3.1-8b-instant",
            "object": "model",
            "owned_by": "groq",
            "tier": "cheap",
            "cost_per_1k_tokens": 0.0001,
            "latency_p50_ms": 180,
            "allowed_plans": ["free", "pro", "team"],
        },
        {
            "id": "gemma2-9b-it",
            "object": "model",
            "owned_by": "groq",
            "tier": "cheap",
            "cost_per_1k_tokens": 0.0002,
            "latency_p50_ms": 200,
            "allowed_plans": ["free", "pro", "team"],
        },
    ]
    return {"object": "list", "data": models_data}

# ── Chat Completions & Prompt Optimization ───────────────────────────────────

@router.post("/chat/completions")
async def chat_completions(
    request: ChatCompletionRequest,
    fastapi_request: Request,
    db: AsyncSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """OpenAI-compatible endpoint resolving BYOK vs Platform keys and executing completions."""
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Resolve all BYOK keys for the user
    dek = await get_or_create_user_dek(user, db)
    stmt = select(UserProviderKey).where(UserProviderKey.user_id == user_id)
    res = await db.execute(stmt)
    byok_records = res.scalars().all()
    byok_keys = {k.provider_id: decrypt_payload(k.encrypted_key, dek) for k in byok_records}

    # Model and Provider resolution
    user_plan = await resolve_user_plan(str(user_id))
    features = get_features(user_plan)

    # Heuristics/autorouting via V2 Engine
    from services.routing_economics import get_v2_engine, RoutingRequest
    
    model_to_provider = {
        "gpt-4o-mini": "openai",
        "gpt-4o": "openai",
        "gpt-4": "openai",
        "claude-3-5-sonnet-20241022": "anthropic",
        "claude-3-5-sonnet": "anthropic",
        "claude-3-5-haiku-20241022": "anthropic",
        "claude-3-5-haiku": "anthropic",
        "llama-3.1-8b-instant": "groq",
        "llama-3.3-70b-versatile": "groq",
        "mixtral-8x7b-32768": "groq",
        "gemma2-9b-it": "groq",
        "gemini-1.5-flash": "gemini",
        "gemini-1.5-pro": "gemini",
    }

    requested_model = request.model
    preferred_prov = model_to_provider.get(requested_model)

    from services.routing.provider_registry import get_registry
    registry = get_registry()
    model_tier = None
    if preferred_prov:
        spec = registry.get(preferred_prov)
        if spec and requested_model in spec.models:
            model_tier = spec.models[requested_model].tier
    
    balance = await get_energy_ledger().get_authoritative_balance(db, str(user_id))
    raw_input_text = "\n".join([m.content for m in request.messages])

    routing_req = RoutingRequest(
        request_id=f"chat-{uuid.uuid4()}",
        user_id=str(user_id),
        org_id=None,
        plan_code=user_plan,
        raw_input=raw_input_text,
        mode=requested_model if requested_model in ["fast", "pro", "architect", "auto"] else "auto",
        wallet_balance=balance,
        preferred_provider=preferred_prov,
        force_tier=requested_model if requested_model in ["cheap", "mid", "high"] else model_tier,
        using_byok=preferred_prov in byok_keys,
    )
    
    engine = get_v2_engine()
    decision = engine.decide(routing_req)
    provider = decision.provider
    model_name = decision.model
    fallback_providers = [item["provider"] for item in decision.fallback_chain]

    # Check BYOK constraint on Free plan
    using_byok = provider in byok_keys

    if not using_byok and user_plan == FREE:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "byok_key_required",
                "message": f"Free tier requires configuring your own API key for '{provider}'.",
            },
        )

    # FIX-GAP2: Reuse PlanContext already computed by RequestLifecycleMiddleware.
    # This avoids a second enforce_plan() call (2 extra Redis round-trips).
    # Fall back to calling enforce_plan() directly only when plan_ctx is absent
    # (integration tests, direct curl without going through middleware, etc.).
    ctx = getattr(fastapi_request.state, "plan_ctx", None)
    if ctx is None:
        ctx = await enforce_plan(
            user_id=str(user_id),
            quota_type="messages",
            plan_code=user_plan,
            using_byok=using_byok,
            raise_on_block=True,
        )

    # Call ModelGateway
    gateway = ModelGateway()
    gateway_messages = [{"role": msg.role, "content": msg.content} for msg in request.messages]
    gateway_req = ModelGatewayRequest(
        messages=gateway_messages,
        model=model_name,
        provider=provider,
        max_tokens=request.max_tokens or ctx.token_cap,
        temperature=request.temperature or 0.2,
        fallback_providers=fallback_providers,
        api_keys=byok_keys if using_byok else None,
        trace_id=getattr(fastapi_request.state, "trace_id", None),
    )

    try:
        gateway_resp = await gateway.call(gateway_req)
    except Exception as exc:
        logger.exception("Unified Completions Gateway call failed: %s", exc)
        raise HTTPException(status_code=502, detail=f"LLM Provider execution error: {str(exc)}")

    # Record usage
    cost_usd = gateway_resp.cost.get("cost_usd", 0.0)
    await record_request_usage(
        user_id=str(user_id),
        quota_type="messages",
        tokens_in=gateway_resp.usage.prompt_tokens,
        tokens_out=gateway_resp.usage.completion_tokens,
        cost_usd=cost_usd,
    )

    # FIX-ISSUE4: BYOK counter increment is now handled by the middleware layer
    # after the response succeeds (status < 400). This ensures atomic/guaranteed
    # increment even if the handler crashes. The middleware-based approach
    # eliminates duplicate increments and race conditions.

    # Record request profitability stats
    try:
        from services.routing.profitability_engine import get_profitability_engine
        prof_eng = get_profitability_engine()
        await prof_eng.record_request(
            provider=provider,
            model=model_name,
            cost_usd=cost_usd,
            credits_charged=cost_usd * 10,
            byok=using_byok,
            plan=user_plan,
            cache_hit=False,
            fallback_used=len(gateway_resp.attempts) > 1,
            retry_count=max(0, len(gateway_resp.attempts) - 1),
        )
    except Exception as prof_err:
        logger.warning("Failed to record request profitability: %s", prof_err)

    # Publish to Redis Stream for Async Billing Ledger
    try:
        from services.billing_event_bus import get_billing_event_bus, UsageCompletedEvent
        from shared_state import redis_client
        if redis_client:
            bus = await get_billing_event_bus(redis_client)
            await bus.publish_usage_completed(UsageCompletedEvent(
                request_id=gateway_resp.request_id or f"chat-{uuid.uuid4()}",
                user_id=str(user_id),
                model=model_name,
                provider=provider,
                input_tokens=gateway_resp.usage.prompt_tokens,
                output_tokens=gateway_resp.usage.completion_tokens,
                cached_tokens=0,
                estimated_cost_usd=str(cost_usd),
                energy_points_used=str(cost_usd * 10),
                route_tier="cheap" if "mini" in model_name or "instant" in model_name else "high",
                cache_layer_hit=None,
                latency_ms=gateway_resp.latency_ms,
                reservation_id=None,
                client_request_id=None,
                org_id=None,
                tokens_in=gateway_resp.usage.prompt_tokens,
                tokens_out=gateway_resp.usage.completion_tokens,
                cache_hit=False,
                fallback_used=len(gateway_resp.attempts) > 1,
                credits_charged=float(cost_usd * 10)
            ))
    except Exception as stream_err:
        logger.warning("Failed to emit usage event to stream: %s", stream_err)

    return {
        "id": f"chatcmpl-{uuid.uuid4()}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model_name,
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": gateway_resp.content,
                },
                "finish_reason": gateway_resp.finish_reason or "stop",
            }
        ],
        "usage": {
            "prompt_tokens": gateway_resp.usage.prompt_tokens,
            "completion_tokens": gateway_resp.usage.completion_tokens,
            "total_tokens": gateway_resp.usage.total_tokens,
        },
    }


@router.post("/optimize")
async def optimize_prompt(
    request: PromptAnalysisRequest,
    http_request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Optimize prompt (migration target for legacy /analyze-prompt)."""
    from services.auth_service import get_current_user_optional, resolve_local_user_id_from_sub, security

    credentials = await security(http_request)
    current_user_sub = await get_current_user_optional(http_request, credentials, db)
    if not current_user_sub:
        client_host = http_request.client.host if http_request.client else "unknown"
        current_user_sub = f"guest:{client_host}"

    local_user_id = await resolve_local_user_id_from_sub(db, current_user_sub)
    user = await db.get(User, local_user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User record not found")

    prompt_request = _build_prompt_request_from_analysis_request(request)
    payload_dict = asdict(prompt_request)
    ExecutionPolicyEngine.normalize_and_coerce_mode(payload_dict)
    prompt_request.target_mode = payload_dict["target_mode"]
    prompt_request.model_provider = payload_dict.get("model_provider", prompt_request.model_provider)
    prompt_request.model_name = payload_dict.get("model_name", prompt_request.model_name)

    await ExecutionPolicyEngine.enforce_rate_limits(http_request, "analyze", limit=30, window_seconds=60)

    tenant, billing_user_id, priority = await ExecutionPolicyEngine.pre_execution_policy(
        subject=user.username,
        payload=payload_dict,
        requested_org_id=request.organization_id,
    )

    prompt_request.target_mode = payload_dict["target_mode"]
    prompt_request.model_provider = payload_dict.get("model_provider", prompt_request.model_provider)
    prompt_request.model_name = payload_dict.get("model_name", prompt_request.model_name)
    prompt_request.request_id = payload_dict.get("request_id", prompt_request.request_id)

    from shared_state import get_tenant_key
    tenant_key = get_tenant_key(http_request) or (tenant.tenant_key if tenant else None)

    return await _run_prompt_analysis(
        prompt_request,
        user_id=user.username,
        priority=priority,
        trace_id=getattr(http_request.state, "trace_id", None),
        billing_user_id=billing_user_id,
        organization_id=tenant.org_id if tenant else None,
        tenant_key=tenant_key,
        background_tasks=background_tasks,
    )


# ── ROI Insights Dashboard ──────────────────────────────────────────────────

@router.get("/insights/dashboard")
async def get_insights_dashboard(
    org_id: Optional[int] = None,
    user_id: int = Depends(get_current_user_id),
):
    """
    Get live ROI dashboard metrics including cost savings, routing decisions,
    cache statistics, speed gains, and model optimization evaluation scores.
    """
    from services.routing.profitability_engine import get_profitability_engine
    from services.routing.evaluation_layer import get_evaluation_layer
    
    prof_eng = get_profitability_engine()
    prof_metrics = await prof_eng.get_metrics()
    
    eval_layer = get_evaluation_layer()
    eval_metrics = await eval_layer.get_stats(org_id)
    
    cache_savings = prof_metrics.get("cache_savings_usd", 0.0)
    
    return {
        "profitability": prof_metrics,
        "evaluation": eval_metrics,
        "summary": {
            "total_saved_usd": round(cache_savings + (prof_metrics.get("total_requests", 0) * 0.0015 * eval_metrics.get("average_prompt_improvement", 0.0)), 4),
            "cache_hit_rate": eval_metrics.get("user_acceptance_rate", 1.0),
            "speedup_factor": 160.0 if prof_metrics.get("cache_savings_usd", 0) > 0 else 1.0,
        }
    }


# ── Workspace Memory Scoped CRUD ────────────────────────────────────────────

class WorkspaceMemoryCreate(BaseModel):
    workspace_id: int
    key: str
    value: str

@router.get("/workspace/memory")
async def get_workspace_memory(
    workspace_id: int,
    db: AsyncSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """Get all key-value memory entries scoped to a workspace."""
    stmt = select(WorkspaceMemory).where(WorkspaceMemory.workspace_id == workspace_id)
    res = await db.execute(stmt)
    memories = res.scalars().all()
    return [{"id": m.id, "key": m.key, "value": m.value, "created_at": m.created_at} for m in memories]

@router.post("/workspace/memory")
async def create_workspace_memory(
    body: WorkspaceMemoryCreate,
    db: AsyncSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """Create or update a key-value memory entry scoped to a workspace."""
    stmt = select(WorkspaceMemory).where(
        WorkspaceMemory.workspace_id == body.workspace_id,
        WorkspaceMemory.key == body.key
    )
    res = await db.execute(stmt)
    existing = res.scalars().first()
    
    if existing:
        existing.value = body.value
        existing.user_id = user_id
        db.add(existing)
    else:
        new_mem = WorkspaceMemory(
            workspace_id=body.workspace_id,
            user_id=user_id,
            key=body.key,
            value=body.value
        )
        db.add(new_mem)
        
    await db.commit()
    return {"status": "success", "message": f"Workspace memory key '{body.key}' saved."}

@router.delete("/workspace/memory")
async def delete_workspace_memory(
    workspace_id: int,
    key: str,
    db: AsyncSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """Delete a key-value memory entry scoped to a workspace."""
    stmt = delete(WorkspaceMemory).where(
        WorkspaceMemory.workspace_id == workspace_id,
        WorkspaceMemory.key == key
    )
    await db.execute(stmt)
    await db.commit()
    return {"status": "success", "message": f"Workspace memory key '{key}' deleted."}


# ── Prompt Version History CRUD ──────────────────────────────────────────────

class PromptVersionCreate(BaseModel):
    version_hash: str
    raw_prompt: str
    config_snapshot: dict
    best_prompt: Optional[str] = None
    result_snapshot: Optional[dict] = None
    model_name: Optional[str] = None
    provider: Optional[str] = None
    latency_ms: Optional[int] = None
    total_tokens: Optional[int] = None

@router.get("/prompt/versions")
async def get_prompt_versions(
    model_name: Optional[str] = None,
    provider: Optional[str] = None,
    limit: int = 20,
    db: AsyncSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """Retrieve history of prompt versions with optional filter parameters."""
    stmt = select(PromptVersion)
    if model_name:
        stmt = stmt.where(PromptVersion.model_name == model_name)
    if provider:
        stmt = stmt.where(PromptVersion.provider == provider)
    stmt = stmt.order_by(PromptVersion.created_at.desc()).limit(limit)
    res = await db.execute(stmt)
    versions = res.scalars().all()
    return [
        {
            "id": v.id,
            "version_hash": v.version_hash,
            "raw_prompt": v.raw_prompt,
            "config_snapshot": v.config_snapshot,
            "best_prompt": v.best_prompt,
            "result_snapshot": v.result_snapshot,
            "model_name": v.model_name,
            "provider": v.provider,
            "latency_ms": v.latency_ms,
            "total_tokens": v.total_tokens,
            "created_at": v.created_at
        }
        for v in versions
    ]

@router.post("/prompt/versions")
async def create_prompt_version(
    body: PromptVersionCreate,
    db: AsyncSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """Record a new prompt version snapshot."""
    stmt = select(PromptVersion).where(PromptVersion.version_hash == body.version_hash)
    res = await db.execute(stmt)
    existing = res.scalars().first()
    
    if existing:
        existing.raw_prompt = body.raw_prompt
        existing.config_snapshot = body.config_snapshot
        existing.best_prompt = body.best_prompt
        existing.result_snapshot = body.result_snapshot
        existing.model_name = body.model_name
        existing.provider = body.provider
        existing.latency_ms = body.latency_ms
        existing.total_tokens = body.total_tokens
        db.add(existing)
        target = existing
    else:
        new_ver = PromptVersion(
            version_hash=body.version_hash,
            raw_prompt=body.raw_prompt,
            config_snapshot=body.config_snapshot,
            best_prompt=body.best_prompt,
            result_snapshot=body.result_snapshot,
            model_name=body.model_name,
            provider=body.provider,
            latency_ms=body.latency_ms,
            total_tokens=body.total_tokens
        )
        db.add(new_ver)
        target = new_ver
        
    await db.commit()
    return {"status": "success", "message": f"Prompt version '{body.version_hash}' recorded.", "id": target.id}
