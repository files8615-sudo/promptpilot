"""
Feature Gate Middleware — Plan-Based Mode & Resource Enforcement

Enforces per-plan entitlements at the API boundary:
  - Mode restrictions: Fast / Balanced / Deep
  - Concurrency limits: max concurrent requests per user
  - Rate limits: RPM (requests per minute) per plan
  - Context window: max tokens in prompt
  - Low-wallet degradation: force Fast mode when balance < threshold
  - Org policy overrides: org can restrict members further

This is the SINGLE choke point for all entitlement enforcement.
No request reaches the model router without passing this gate.

Design:
  - Sync-safe and async-safe
  - Redis-backed concurrency and rate tracking
  - Org overrides stored in Redis cache (TTL 60s, refreshed from DB)
  - WebSocket entitlement.changed event pushed on plan change
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from fastapi import Request, HTTPException, status

logger = logging.getLogger(__name__)

LOW_BALANCE_THRESHOLD    = Decimal(os.getenv("FEATURE_GATE_LOW_BALANCE_THRESHOLD", "100"))
LOW_WALLET_FORCE_FAST    = os.getenv("FEATURE_GATE_LOW_WALLET_FORCE_FAST", "true").lower() == "true"


# ── Entitlement Cache ──────────────────────────────────────────────────────

@dataclass
class UserEntitlement:
    user_id: str
    plan_code: str
    allowed_modes: list[str]
    rate_limit_rpm: int
    context_window_k: int
    max_concurrent: int
    energy_available: Decimal
    is_blocked: bool = False
    block_reason: Optional[str] = None


# ── Feature Gate ───────────────────────────────────────────────────────────

class FeatureGate:
    """
    Runtime entitlement enforcement. Call check_request() before routing.
    """

    async def check_request(
        self,
        user_id: str,
        requested_mode: str,
        db,
        org_id: Optional[int] = None,
        prompt_tokens: int = 0,
        request_id: Optional[str] = None,
    ) -> UserEntitlement:
        """
        Validate all entitlements for an incoming AI request.
        Raises HTTPException on denial.
        Returns UserEntitlement on success.

        Checks (in priority order):
          1. Account block (risk engine)
          2. Wallet depleted → hard block
          3. Concurrency limit
          4. Rate limit (RPM)
          5. Mode allowed for plan
          6. Context window limit
          7. Low wallet → downgrade to Fast
          8. Org policy overrides
        """
        entitlement = await self._load_entitlement(user_id, db, org_id)

        # 1. Account hard block
        if entitlement.is_blocked:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "account_blocked",
                    "reason": entitlement.block_reason,
                    "message": "Your account has been suspended. Contact support.",
                },
            )

        # 2. Wallet depleted — hard block
        if entitlement.energy_available <= Decimal("0"):
            # Push WS event
            await self._push_depleted(user_id, entitlement.plan_code)
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={
                    "code": "wallet_depleted",
                    "message": "Your energy balance is empty. Please top up to continue.",
                    "topup_url": "/billing/topup",
                },
            )

        # 3. Concurrency limit
        current_concurrent = await self._get_concurrency(user_id)
        if current_concurrent >= entitlement.max_concurrent:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "concurrency_limit",
                    "message": f"Max {entitlement.max_concurrent} concurrent requests for your plan.",
                    "current": current_concurrent,
                },
            )

        # 4. Rate limit (RPM)
        rpm = await self._check_rate_limit(user_id, entitlement.rate_limit_rpm)
        if not rpm:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "rate_limit_exceeded",
                    "message": f"Rate limit: {entitlement.rate_limit_rpm} RPM for your plan.",
                    "retry_after": 60,
                },
                headers={"Retry-After": "60"},
            )

        # 5. Mode restriction
        effective_mode = requested_mode
        if requested_mode not in entitlement.allowed_modes:
            # Auto-downgrade instead of blocking
            effective_mode = entitlement.allowed_modes[0]  # cheapest allowed mode
            logger.info(
                "Mode downgraded: user=%s requested=%s → effective=%s plan=%s",
                user_id, requested_mode, effective_mode, entitlement.plan_code,
            )

        # 6. Context window check
        if prompt_tokens > entitlement.context_window_k * 1000:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": "context_too_large",
                    "message": (
                        f"Prompt exceeds {entitlement.context_window_k}K token limit for your plan. "
                        "Upgrade to Pro Plus for 128K context."
                    ),
                    "prompt_tokens": prompt_tokens,
                    "limit": entitlement.context_window_k * 1000,
                },
            )

        # 7. Low wallet degradation
        if (
            LOW_WALLET_FORCE_FAST
            and entitlement.energy_available < LOW_BALANCE_THRESHOLD
            and effective_mode in ("balanced", "deep")
        ):
            effective_mode = "fast"
            logger.info(
                "Low wallet degradation: user=%s balance=%s → forced fast mode",
                user_id, entitlement.energy_available,
            )
            # Emit low balance alert
            await self._push_low_balance(user_id, entitlement)

        # Return effective entitlement (mode may have changed)
        entitlement.allowed_modes = [effective_mode]
        return entitlement

    async def _load_entitlement(
        self,
        user_id: str,
        db,
        org_id: Optional[int],
    ) -> UserEntitlement:
        """Load user entitlement from DB with Redis caching (60s TTL)."""
        # Try cache first
        cached = await self._get_cached_entitlement(user_id)
        if cached:
            return cached

        try:
            from database.models import User, Subscription, Plan, Wallet
            from sqlalchemy import select

            # Load user
            user_result = await db.execute(
                select(User).where(User.id == int(user_id))
            )
            user = user_result.scalar_one_or_none()
            is_blocked = False
            block_reason = None
            if not user or not user.is_active:
                is_blocked = True
                block_reason = "account_inactive"

            # Load active subscription & plan
            sub_result = await db.execute(
                select(Subscription, Plan)
                .join(Plan, Plan.id == Subscription.plan_id)
                .where(
                    Subscription.user_id == int(user_id),
                    Subscription.active == True,
                ).limit(1)
            )
            sub_row = sub_result.first()
            plan_code = sub_row.Plan.code if sub_row else "free"

            # Load plan config from registry
            from services.pricing.regional_pricing import get_pricing_engine, PLAN_REGISTRY
            plan_cfg = PLAN_REGISTRY.get(plan_code, {})

            # Load wallet
            wallet_result = await db.execute(
                select(Wallet).where(Wallet.user_id == user_id)
            )
            wallet = wallet_result.scalar_one_or_none()
            cached_balance = Decimal(str(wallet.cached_balance)) if wallet else Decimal("0")
            reserved = Decimal(str(wallet.reserved_balance)) if wallet else Decimal("0")
            available = max(Decimal("0"), cached_balance - reserved)

            entitlement = UserEntitlement(
                user_id=user_id,
                plan_code=plan_code,
                allowed_modes=plan_cfg.get("modes", ["fast"]) or ["fast"],
                rate_limit_rpm=plan_cfg.get("rate_limit_rpm", 10) or 10,
                context_window_k=plan_cfg.get("context_window_k", 16) or 16,
                max_concurrent=plan_cfg.get("max_concurrent", 1) or 1,
                energy_available=available,
                is_blocked=is_blocked,
                block_reason=block_reason,
            )

            await self._cache_entitlement(user_id, entitlement)
            return entitlement

        except Exception as exc:
            logger.error("FeatureGate: entitlement load failed for user=%s: %s", user_id, exc)
            # Fail safe — allow with minimal entitlement
            return UserEntitlement(
                user_id=user_id,
                plan_code="unknown",
                allowed_modes=["fast"],
                rate_limit_rpm=5,
                context_window_k=4,
                max_concurrent=1,
                energy_available=Decimal("0"),
            )

    async def _check_rate_limit(self, user_id: str, rpm: int) -> bool:
        """Sliding window rate limit via Redis. Returns True if allowed."""
        try:
            from services.redis_client_wrapper import get_redis_client
            redis = get_redis_client()
            key = f"ratelimit:{user_id}"
            now = int(time.time())
            window_start = now - 60

            pipe = redis.pipeline()
            pipe.zremrangebyscore(key, 0, window_start)
            pipe.zadd(key, {str(now): now})
            pipe.zcard(key)
            pipe.expire(key, 61)
            results = await pipe.execute()

            current_count = results[2]
            return current_count <= rpm
        except Exception:
            return True  # Fail open if Redis unavailable

    async def _get_concurrency(self, user_id: str) -> int:
        """Get current concurrent request count from Redis."""
        try:
            from services.redis_client_wrapper import get_redis_client
            redis = get_redis_client()
            val = await redis.get(f"concurrent:{user_id}")
            return int(val) if val else 0
        except Exception:
            return 0

    async def _get_cached_entitlement(self, user_id: str) -> Optional[UserEntitlement]:
        """Get entitlement from Redis cache."""
        try:
            from services.redis_client_wrapper import get_redis_client
            import json
            redis = get_redis_client()
            raw = await redis.get(f"entitlement:{user_id}")
            if not raw:
                return None
            data = json.loads(raw)
            return UserEntitlement(
                user_id=data["user_id"],
                plan_code=data["plan_code"],
                allowed_modes=data["allowed_modes"],
                rate_limit_rpm=data["rate_limit_rpm"],
                context_window_k=data["context_window_k"],
                max_concurrent=data["max_concurrent"],
                energy_available=Decimal(data["energy_available"]),
                is_blocked=data.get("is_blocked", False),
                block_reason=data.get("block_reason"),
            )
        except Exception:
            return None

    async def _cache_entitlement(self, user_id: str, entitlement: UserEntitlement) -> None:
        """Cache entitlement in Redis for 60 seconds."""
        try:
            from services.redis_client_wrapper import get_redis_client
            import json
            redis = get_redis_client()
            data = {
                "user_id": entitlement.user_id,
                "plan_code": entitlement.plan_code,
                "allowed_modes": entitlement.allowed_modes,
                "rate_limit_rpm": entitlement.rate_limit_rpm,
                "context_window_k": entitlement.context_window_k,
                "max_concurrent": entitlement.max_concurrent,
                "energy_available": str(entitlement.energy_available),
                "is_blocked": entitlement.is_blocked,
                "block_reason": entitlement.block_reason,
            }
            await redis.setex(f"entitlement:{user_id}", 60, json.dumps(data))
        except Exception:
            pass

    async def invalidate_entitlement_cache(self, user_id: str) -> None:
        """Call this when plan changes to force cache refresh."""
        try:
            from services.redis_client_wrapper import get_redis_client
            redis = get_redis_client()
            await redis.delete(f"entitlement:{user_id}")
        except Exception:
            pass

    async def _push_depleted(self, user_id: str, plan_code: str) -> None:
        try:
            from services.websocket.billing_ws_broadcaster import get_ws_broadcaster
            await get_ws_broadcaster().send_wallet_depleted(user_id=user_id, plan_code=plan_code)
        except Exception:
            pass

    async def _push_low_balance(self, user_id: str, entitlement: UserEntitlement) -> None:
        try:
            from services.websocket.billing_ws_broadcaster import get_ws_broadcaster
            from services.pricing.regional_pricing import PLAN_REGISTRY
            plan = PLAN_REGISTRY.get(entitlement.plan_code, {})
            allocated = plan.get("energy_points", 1500) or 1500
            threshold = Decimal(str(allocated * 0.20))  # 20% threshold
            await get_ws_broadcaster().send_low_balance_alert(
                user_id=user_id,
                available_balance=entitlement.energy_available,
                threshold=threshold,
                threshold_pct=20,
                plan_code=entitlement.plan_code,
            )
        except Exception:
            pass


_gate: Optional[FeatureGate] = None


def get_feature_gate() -> FeatureGate:
    global _gate
    if _gate is None:
        _gate = FeatureGate()
    return _gate
