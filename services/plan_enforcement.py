"""
Plan Enforcement Middleware -- Phase 3-6 Integration

This is the single entry point called at the START of every request.
It enforces all plan-based rules in one place:

1. Resolve user plan
2. Check feature availability
3. Check quota remaining
4. Enforce cost ceiling -> downgrade if needed
5. Check abuse signal
6. Return: PlanContext (plan, allowed, tier_override, token_cap, downgrade_mode)

FIX-GAP3: Free plan BYOK users now have a monthly request-count cap
(BYOK_FREE_MONTHLY_LIMIT, default 50) enforced independently of managed AI
cost.  The counter is stored in Redis at usage:byok:{user_id}:{YYYY-MM}.

FIX-GAP2: enforce_plan() result is stored on request.state.plan_ctx by the
middleware via store_plan_ctx_on_request().  Route handlers must read it from
there instead of calling enforce_plan() a second time, avoiding duplicate
Redis reads while preserving all security checks.

Usage in routers/prompts.py:
    ctx = await enforce_plan(user_id=str(user_id), quota_type="messages")
    if ctx.downgraded:
        prompt_request.target_mode = "fast"
    prompt_request.token_cap = ctx.token_cap

Usage in api.py mode endpoints:
    ctx = await enforce_plan(user_id=str(user_id), quota_type="reasoning")
    if not ctx.allowed:
        raise ctx.to_exception()
"""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from typing import Optional

from fastapi import HTTPException

logger = logging.getLogger(__name__)

# Redis TTL for cached plan lookups (avoid DB hit every request)
PLAN_CACHE_TTL = int(os.getenv("PLAN_CACHE_TTL", "120"))   # 2 minutes


@dataclass
class PlanContext:
    user_id: str
    plan_code: str                  # "free" | "starter" | "pro" | "team"
    allowed: bool                   # False = block request
    block_reason: str               # why we blocked
    tier_override: Optional[str]    # force routing to "cheap" | "mid" | None
    token_cap: int                  # enforced max_tokens for this request
    downgraded: bool                # True if we reduced quality to stay within budget
    downgrade_reason: str           # human-readable downgrade reason
    quota_remaining: int            # remaining quota for the requested quota_type
    cost_usd_today: float           # user's spend so far today
    cost_usd_month: float           # user's spend so far this month
    is_abuse_flagged: bool          # True if spike detected
    using_byok: bool = False        # True if this request used a BYOK key
    byok_remaining: int = 0         # remaining BYOK monthly requests (Free plan only)

    def to_exception(self) -> HTTPException:
        """Raises appropriate HTTP error based on block reason."""
        if (
            "quota_exceeded" in self.block_reason
            or "feature_not_available" in self.block_reason
            or "managed_cost_ceiling_exceeded" in self.block_reason
        ):
            return HTTPException(
                status_code=402,
                detail={
                    "error": self.block_reason,
                    "plan": self.plan_code,
                    "message": f"Upgrade your plan to access this feature.",
                    "upgrade_url": "/pricing",
                },
            )
        if "abuse" in self.block_reason:
            return HTTPException(
                status_code=429,
                detail={
                    "error": "abuse_throttle",
                    "message": "Too many requests. Please slow down.",
                    "retry_after": 60,
                },
                headers={"Retry-After": "60"},
            )
        return HTTPException(
            status_code=429,
            detail={"error": self.block_reason, "plan": self.plan_code},
        )


async def resolve_user_plan(user_id: str) -> str:
    """
    Resolve the canonical plan code for a user.
    Cached in Redis for PLAN_CACHE_TTL seconds to avoid repeated DB hits.
    """
    from services.redis_client_wrapper import get_redis_wrapper
    from services.plan_config import plan_from_db_code, FREE

    wrapper = get_redis_wrapper()
    cache_key = f"plan_cache:{user_id}"

    # Try Redis cache first
    cached = await wrapper.execute(
        lambda r: r.get(cache_key),
        fallback_value=None,
        label="plan_cache_get",
    )
    if cached:
        return str(cached)

    # Fallback: DB lookup
    plan_code = FREE
    try:
        from database.models import AsyncSessionLocal, Plan, Subscription
        from sqlalchemy import select
        async with AsyncSessionLocal() as db:
            sub_q = await db.execute(
                select(Subscription)
                .where(Subscription.user_id == int(user_id), Subscription.active == True)
                .limit(1)
            )
            sub = sub_q.scalars().first()
            if sub:
                plan_q = await db.execute(select(Plan).where(Plan.id == sub.plan_id))
                plan = plan_q.scalars().first()
                if plan:
                    plan_code = plan_from_db_code(plan.code)
    except Exception as exc:
        logger.warning("Plan lookup failed for user %s: %s -- defaulting to free", user_id, exc)

    # Cache result
    await wrapper.execute(
        lambda r: r.set(cache_key, plan_code, ex=PLAN_CACHE_TTL),
        fallback_value=None,
        label="plan_cache_set",
    )
    return plan_code


async def invalidate_plan_cache(user_id: str, downgrade_to: str = "free") -> None:
    """Flush (and optionally overwrite) the plan cache after a subscription change.

    G-BILLING-1 FIX: We first write the target plan code with a short TTL (10 s)
    before deleting the key.  If Redis is unavailable and the delete silently
    no-ops (wrapper fallback), the stale paid-plan cache would otherwise persist
    for up to PLAN_CACHE_TTL (120 s) after a cancel/downgrade.  Writing first
    ensures the cache reflects the correct (lower) plan even when the delete
    fails — the short TTL then self-heals within seconds.

    P3-3 FIX (multi-pod): Also publishes a Redis pub/sub message on channel
    'plan_cache_invalidate' so all other worker pods immediately drop their
    local in-memory plan_cache entry for this user_id.  Without this, each pod
    independently holds a 2-minute stale window after a downgrade/cancellation.

    Pass downgrade_to='free' (default) for cancellations.
    Pass downgrade_to=None to just invalidate without overwriting (upgrades).
    """
    from services.redis_client_wrapper import get_redis_wrapper
    wrapper = get_redis_wrapper()
    cache_key = f"plan_cache:{user_id}"

    if downgrade_to:
        # Write the safe fallback plan FIRST so a subsequent failed delete
        # is harmless — the short TTL self-heals.
        await wrapper.execute(
            lambda r: r.set(cache_key, downgrade_to, ex=10),
            fallback_value=None,
            label="plan_cache_downgrade_write",
        )

    # Then delete to force a fresh DB lookup on the very next request.
    await wrapper.execute(
        lambda r: r.delete(cache_key),
        fallback_value=None,
        label="plan_cache_del",
    )

    # P3-3 FIX: Broadcast invalidation to all pods via pub/sub.
    # Each pod must subscribe to 'plan_cache_invalidate' and evict its local cache.
    # The message format is "user_id:new_plan" so subscribers know what to write.
    try:
        pubsub_message = f"{user_id}:{downgrade_to or 'invalidate'}"
        await wrapper.execute(
            lambda r: r.publish("plan_cache_invalidate", pubsub_message),
            fallback_value=None,
            label="plan_cache_pubsub_invalidate",
        )
        logger.info(
            "plan_cache.broadcast_invalidate user_id=%s downgrade_to=%s",
            user_id, downgrade_to,
        )
    except Exception as exc:
        # Non-fatal: other pods will still self-heal within PLAN_CACHE_TTL seconds.
        logger.warning("plan_cache pub/sub invalidate failed for user %s: %s", user_id, exc)



async def _check_byok_free_quota(user_id: str, tracker) -> tuple[bool, int]:
    """
    FIX-GAP3: Check the monthly BYOK request count for Free plan users.

    Uses a dedicated Redis counter at key usage:byok:{user_id}:{YYYY-MM}
    so it is completely independent of the managed AI cost ceiling.

    Returns (allowed: bool, byok_remaining: int).
    """
    from datetime import datetime, timezone
    from services.plan_config import BYOK_FREE_MONTHLY_LIMIT
    from services.redis_client_wrapper import get_redis_wrapper

    month_key = datetime.now(timezone.utc).strftime("%Y-%m")
    redis_key = f"usage:byok:{user_id}:{month_key}"

    wrapper = get_redis_wrapper()
    try:
        raw = await wrapper.execute(
            lambda r: r.get(redis_key),
            fallback_value=None,
            label="byok_free_count_get",
        )
        used = int(raw) if raw else 0
    except Exception:
        used = 0

    remaining = max(0, BYOK_FREE_MONTHLY_LIMIT - used)
    return (used < BYOK_FREE_MONTHLY_LIMIT, remaining)


async def increment_byok_free_counter(user_id: str) -> None:
    """
    FIX-GAP3: Atomically increment the monthly BYOK request counter for Free
    plan users AFTER a successful request.  Sets a 35-day expiry so keys
    auto-expire without a cleanup job.
    """
    from datetime import datetime, timezone
    from services.redis_client_wrapper import get_redis_wrapper

    month_key = datetime.now(timezone.utc).strftime("%Y-%m")
    redis_key = f"usage:byok:{user_id}:{month_key}"

    wrapper = get_redis_wrapper()
    try:
        # INCR + EXPIRE in a pipeline to keep it atomic.
        async def _incr(r):
            pipe = r.pipeline()
            pipe.incr(redis_key)
            pipe.expire(redis_key, 35 * 24 * 3600)  # 35 days
            return await pipe.execute()

        await wrapper.execute(
            _incr,
            fallback_value=None,
            label="byok_free_count_incr",
        )
    except Exception as exc:
        logger.warning("increment_byok_free_counter failed for user %s: %s", user_id, exc)


async def enforce_plan(
    user_id: str,
    quota_type: str = "messages",       # "messages" | "reasoning" | "agent" | "developer"
    plan_code: Optional[str] = None,    # supply if already resolved
    using_byok: bool = False,           # BYOK calls may continue after managed credits run out
    raise_on_block: bool = False,
) -> PlanContext:
    """
    Enforce all plan rules for this request.

    Returns PlanContext with routing/token decisions.
    If raise_on_block=True, raises HTTPException instead of returning allowed=False.
    """
    from services.plan_config import (
        normalize_plan, get_features, get_quotas,
        get_model_constraints, get_cost_ceilings, get_downgrade_policy,
        FREE,
    )
    from services.usage_tracker import get_usage_tracker

    tracker = get_usage_tracker()

    # 1. Resolve plan
    if plan_code:
        plan = normalize_plan(plan_code)
    else:
        plan = await resolve_user_plan(user_id)

    features = get_features(plan)
    quotas = get_quotas(plan)
    constraints = get_model_constraints(plan)
    ceilings = get_cost_ceilings(plan)
    downgrade_policy = get_downgrade_policy(plan)

    # 2. Abuse check (before any expensive DB/Redis ops)
    is_abusive, abuse_reason = await tracker.check_abuse(user_id)
    if is_abusive:
        ctx = PlanContext(
            user_id=user_id, plan_code=plan, allowed=False,
            block_reason="abuse_throttle",
            tier_override="cheap", token_cap=300,
            downgraded=True, downgrade_reason=abuse_reason,
            quota_remaining=0, cost_usd_today=0, cost_usd_month=0,
            is_abuse_flagged=True,
        )
        if raise_on_block:
            raise ctx.to_exception()
        return ctx

    # 3. Feature gate
    feature_available = {
        "messages":  True,
        "reasoning": features.reasoning_mode,
        "agent":     features.agent_mode,
        "developer": features.developer_mode,
    }.get(quota_type, True)

    if not feature_available:
        ctx = PlanContext(
            user_id=user_id, plan_code=plan, allowed=False,
            block_reason="feature_not_available",
            tier_override="cheap", token_cap=quotas.max_tokens_per_request,
            downgraded=False, downgrade_reason="",
            quota_remaining=0, cost_usd_today=0, cost_usd_month=0,
            is_abuse_flagged=False,
        )
        if raise_on_block:
            raise ctx.to_exception()
        return ctx

    # 4. Quota check
    allowed_quota, remaining = await tracker.check_and_gate(
        user_id=user_id, plan_code=plan, quota_type=quota_type,
    )
    if not allowed_quota:
        # Apply downgrade policy
        if downgrade_policy.on_message_limit == "block" or quota_type != "messages":
            ctx = PlanContext(
                user_id=user_id, plan_code=plan, allowed=False,
                block_reason="quota_exceeded",
                tier_override="cheap", token_cap=200,
                downgraded=True, downgrade_reason=f"{quota_type} quota exhausted",
                quota_remaining=0, cost_usd_today=0, cost_usd_month=0,
                is_abuse_flagged=False,
            )
            if raise_on_block:
                raise ctx.to_exception()
            return ctx
        # "warn" policy: allow message but log warning
        logger.warning("User %s exceeded %s quota on plan %s -- serving with warning", user_id, quota_type, plan)

    # 5. Cost ceiling check
    daily_cost = await tracker.get_daily_cost(user_id)
    monthly_cost = await tracker.get_monthly_cost(user_id)

    # FIX-GAP3: BYOK Free monthly request-count cap (independent of managed cost).
    # This prevents unlimited usage even when BYOK bypasses the $0.01 cost ceiling.
    if using_byok and plan == FREE and features.byok_request_cap:
        byok_allowed, byok_remaining = await _check_byok_free_quota(user_id, tracker)
        if not byok_allowed:
            ctx = PlanContext(
                user_id=user_id, plan_code=plan, allowed=False,
                block_reason="byok_free_monthly_limit_exceeded",
                tier_override="cheap", token_cap=200,
                downgraded=True,
                downgrade_reason=(
                    f"Free plan BYOK monthly request limit reached. "
                    f"Upgrade to Pro for higher limits."
                ),
                quota_remaining=0,
                cost_usd_today=daily_cost,
                cost_usd_month=monthly_cost,
                is_abuse_flagged=False,
            )
            if raise_on_block:
                raise HTTPException(
                    status_code=402,
                    detail={
                        "error": "byok_free_monthly_limit_exceeded",
                        "plan": plan,
                        "message": ctx.downgrade_reason,
                        "upgrade_url": "/pricing",
                    },
                )
            return ctx
    else:
        byok_remaining = 0  # not applicable

    if not using_byok and plan == FREE and monthly_cost >= ceilings.per_month_usd:
        ctx = PlanContext(
            user_id=user_id, plan_code=plan, allowed=False,
            block_reason="managed_cost_ceiling_exceeded",
            tier_override="cheap", token_cap=200,
            downgraded=True,
            downgrade_reason=f"Managed monthly credits exhausted (${monthly_cost:.4f})",
            quota_remaining=max(0, remaining),
            cost_usd_today=daily_cost,
            cost_usd_month=monthly_cost,
            is_abuse_flagged=False,
        )
        if raise_on_block:
            raise ctx.to_exception()
        return ctx

    tier_override = None
    token_cap = quotas.max_tokens_per_request
    downgraded = False
    downgrade_reason = ""

    # Apply model plan constraints first
    if not features.advanced_models:
        tier_override = "cheap"   # FREE: force Groq cheap always
    elif not features.full_model_access:
        # PRO: cap at mid (with small probability of high)
        import random
        if random.random() > constraints.high_tier_probability:
            tier_override = "mid"

    # Daily cost ceiling
    if daily_cost >= ceilings.per_day_usd:
        tier_override = downgrade_policy.downgrade_tier_to
        token_cap = int(quotas.max_tokens_per_request * (1 - downgrade_policy.reduce_tokens_pct / 100))
        downgraded = True
        downgrade_reason = f"Daily cost ceiling hit (${daily_cost:.4f} / ${ceilings.per_day_usd:.4f})"
        logger.info("Cost ceiling: user=%s downgraded -> %s tokens=%d", user_id, tier_override, token_cap)

    # Monthly cost ceiling (stricter)
    elif monthly_cost >= ceilings.per_month_usd * 0.90:
        # At 90% of monthly budget -> start degrading
        pct_over = monthly_cost / ceilings.per_month_usd
        if pct_over >= 1.0:
            tier_override = downgrade_policy.downgrade_tier_to
            token_cap = int(quotas.max_tokens_per_request * 0.5)
            downgraded = True
            downgrade_reason = f"Monthly cost ceiling exceeded (${monthly_cost:.4f})"
        else:
            # 90–100%: soft degrade (reduce tokens only)
            token_cap = int(quotas.max_tokens_per_request * (1 - (pct_over - 0.9) * 5))
            downgraded = True
            downgrade_reason = f"Approaching monthly limit ({pct_over * 100:.0f}%)"

    # Enforce plan's minimum tier constraint
    if tier_override is None:
        tier_override = None  # let router decide
    elif features.advanced_models and tier_override == "cheap":
        pass  # respect cost downgrade even for PRO

    # FIX-ISSUE4: Do NOT increment the counter here — it is now handled by
    # the middleware layer after the response succeeds (status < 400).
    # This ensures the counter is incremented exactly once per successful
    # request, even if the handler crashes after enforce_plan() returns.
    # The byok_remaining value is intentionally the PRE-increment value so
    # callers can surface "N requests remaining" to the user at request time.
    # (Unchanged Behavior §3.11 — byok_remaining is still returned in PlanContext)

    return PlanContext(
        user_id=user_id,
        plan_code=plan,
        allowed=True,
        block_reason="",
        tier_override=tier_override,
        token_cap=max(100, token_cap),
        downgraded=downgraded,
        downgrade_reason=downgrade_reason,
        quota_remaining=max(0, remaining),
        cost_usd_today=daily_cost,
        cost_usd_month=monthly_cost,
        is_abuse_flagged=is_abusive,
        using_byok=using_byok,
        byok_remaining=byok_remaining,
    )


def store_plan_ctx_on_request(request, ctx: PlanContext) -> None:
    """
    FIX-GAP2: Store the PlanContext computed by the middleware on
    request.state.plan_ctx so route handlers can read it without calling
    enforce_plan() a second time (which costs two extra Redis round-trips).

    Usage in middleware::

        ctx = await enforce_plan(..., raise_on_block=True)
        store_plan_ctx_on_request(request, ctx)

    Usage in route handler::

        ctx = getattr(fastapi_request.state, "plan_ctx", None)
        if ctx is None:
            # Fallback: enforce_plan not run by middleware (e.g., direct test)
            ctx = await enforce_plan(user_id=str(user_id), ...)
    """
    try:
        request.state.plan_ctx = ctx
    except Exception as exc:  # pragma: no cover
        logger.warning("store_plan_ctx_on_request: could not set state: %s", exc)


async def record_request_usage(
    user_id: str,
    quota_type: str,
    tokens_in: int = 0,
    tokens_out: int = 0,
    cost_usd: float = 0.0,
) -> None:
    """
    Call AFTER a successful LLM call to record usage.
    Non-blocking -- errors are logged but never surface to the user.
    """
    from services.usage_tracker import get_usage_tracker
    try:
        tracker = get_usage_tracker()
        await tracker.increment(
            user_id=user_id,
            quota_type=quota_type,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost_usd,
        )
    except Exception as exc:
        logger.warning("Failed to record usage for user %s: %s", user_id, exc)
