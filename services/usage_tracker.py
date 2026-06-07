"""
Usage Tracking Service -- Phase 2

Tracks per-user, per-month usage in Redis with automatic monthly reset.

Redis key schema:
    usage:{user_id}:{YYYY-MM}                  HASH -> all quota counters
    usage:cost:{user_id}:{YYYY-MM-DD}          STRING (float, micro-USD) -> daily
    usage:cost:{user_id}:{YYYY-MM}             STRING (float, micro-USD) -> monthly
    usage:abuse:{user_id}                      HASH -> spike detection

All counters use atomic HINCRBY for correctness under concurrent requests.
TTL: 35 days (ensures monthly data survives billing cycles).

Fields in usage:{user_id}:{YYYY-MM}:
    messages          integer
    reasoning         integer
    agent_runs        integer
    dev_prompts       integer
    tokens_in         integer
    tokens_out        integer
    cost_micro_usd    integer (1 USD = 1,000,000 micro-USD, avoids float precision)

Usage:
    tracker = get_usage_tracker()
    remaining = await tracker.check_quota(user_id="42", plan="pro", quota_type="reasoning")
    if remaining <= 0:
        # fallback
    await tracker.increment(user_id="42", plan="pro", quota_type="reasoning", tokens_in=400, tokens_out=600, cost_usd=0.012)
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException

logger = logging.getLogger(__name__)

USAGE_TTL_SECONDS = int(os.getenv("USAGE_TTL_SECONDS", str(35 * 24 * 3600)))  # 35 days
DAILY_COST_TTL = 25 * 3600   # 25h
ABUSE_WINDOW = int(os.getenv("ABUSE_WINDOW_SECONDS", "3600"))  # 1h
ABUSE_SPIKE_THRESHOLD = int(os.getenv("ABUSE_SPIKE_THRESHOLD", "50"))  # requests per hour

# Quota field name map
QUOTA_FIELD_MAP = {
    "messages":   "messages",
    "reasoning":  "reasoning",
    "agent":      "agent_runs",
    "developer":  "dev_prompts",
}


def _month_key(user_id: str) -> str:
    now = datetime.now(timezone.utc)
    return f"usage:{user_id}:{now.strftime('%Y-%m')}"


def _day_key_cost(user_id: str) -> str:
    now = datetime.now(timezone.utc)
    return f"usage:cost:{user_id}:{now.strftime('%Y-%m-%d')}"


def _month_key_cost(user_id: str) -> str:
    now = datetime.now(timezone.utc)
    return f"usage:cost:{user_id}:{now.strftime('%Y-%m')}"


def _abuse_key(user_id: str) -> str:
    return f"usage:abuse:{user_id}"


# ── Lua: atomic HINCRBY multiple fields ────────────────────────
_TRACK_USAGE_LUA = """
local key    = KEYS[1]
local ttl    = tonumber(ARGV[1])
local fields = cjson.decode(ARGV[2])
for k, v in pairs(fields) do
    redis.call('HINCRBY', key, k, v)
end
redis.call('EXPIRE', key, ttl)
return redis.call('HGETALL', key)
"""

# ── Lua: read multiple hash fields ────────────────────────────
_GET_USAGE_LUA = """
local key = KEYS[1]
local fields = cjson.decode(ARGV[1])
local result = {}
for _, f in ipairs(fields) do
    result[#result + 1] = f
    result[#result + 1] = redis.call('HGET', key, f) or '0'
end
return result
"""


class UsageTracker:
    """Redis-backed usage tracker with automatic monthly reset."""

    async def get_usage(self, user_id: str) -> dict:
        """Get current month's usage for a user."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        key = _month_key(user_id)

        fields = list(QUOTA_FIELD_MAP.values()) + ["tokens_in", "tokens_out", "cost_micro_usd"]

        result = await wrapper.execute(
            lambda r: r.hmget(key, *fields),
            fallback_value=None,
            label="usage_get",
        )

        if result is None:
            return {f: 0 for f in fields}

        return {
            field: int(val or 0)
            for field, val in zip(fields, result)
        }

    async def get_quota_remaining(
        self,
        user_id: str,
        plan_code: str,
        quota_type: str,  # "messages" | "reasoning" | "agent" | "developer"
    ) -> int:
        """
        Returns remaining quota for a quota type.
        Negative = over limit.
        """
        from services.plan_config import get_quotas
        quotas = get_quotas(plan_code)
        quota_limits = {
            "messages":  quotas.messages_per_month,
            "reasoning": quotas.reasoning_per_month,
            "agent":     quotas.agent_runs_per_month,
            "developer": quotas.dev_prompts_per_month,
        }
        limit = quota_limits.get(quota_type, 0)
        if limit == 0:
            return 0  # feature not available

        field = QUOTA_FIELD_MAP.get(quota_type, quota_type)
        usage = await self._get_field(user_id, field)
        return limit - usage

    async def check_and_gate(
        self,
        user_id: str,
        plan_code: str,
        quota_type: str,
        raise_on_limit: bool = False,
    ) -> tuple[bool, int]:
        """
        Check if user has quota remaining.
        Returns (allowed: bool, remaining: int).
        If raise_on_limit=True, raises HTTPException(402).
        """
        from services.plan_config import get_features, get_next_plan_code, normalize_plan
        plan = normalize_plan(plan_code)
        features = get_features(plan)

        # Feature gate first
        feature_map = {
            "reasoning": features.reasoning_mode,
            "agent":     features.agent_mode,
            "developer": features.developer_mode,
            "messages":  True,  # always allowed (quota may block)
        }
        if not feature_map.get(quota_type, True):
            if raise_on_limit:
                raise HTTPException(
                    status_code=402,
                    detail={
                        "error": "feature_not_available",
                        "quota_type": quota_type,
                        "plan": plan,
                        "message": f"{quota_type.replace('_', ' ').title()} is not available on {plan.replace('_', ' ').title()} plan.",
                        "upgrade_to": get_next_plan_code(plan),
                    },
                )
            return False, 0

        remaining = await self.get_quota_remaining(user_id, plan, quota_type)
        if remaining <= 0:
            if raise_on_limit:
                raise HTTPException(
                    status_code=429,
                    detail={
                        "error": "quota_exceeded",
                        "quota_type": quota_type,
                        "plan": plan,
                        "message": f"Monthly {quota_type} quota exhausted.",
                        "remaining": 0,
                        "upgrade_to": get_next_plan_code(plan),
                    },
                )
            return False, 0

        return True, remaining

    async def increment(
        self,
        user_id: str,
        quota_type: str,              # "messages" | "reasoning" | "agent" | "developer"
        tokens_in: int = 0,
        tokens_out: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        """Atomically increment usage counters."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        key = _month_key(user_id)
        field = QUOTA_FIELD_MAP.get(quota_type, quota_type)
        cost_micro = int(cost_usd * 1_000_000)

        updates: dict[str, int] = {field: 1}
        if tokens_in > 0:
            updates["tokens_in"] = tokens_in
        if tokens_out > 0:
            updates["tokens_out"] = tokens_out
        if cost_micro > 0:
            updates["cost_micro_usd"] = cost_micro

        import json
        await wrapper.execute_lua(
            _TRACK_USAGE_LUA, 1,
            key, str(USAGE_TTL_SECONDS), json.dumps(updates),
            fallback_value=None,
            timeout=0.2,
            label="usage_increment",
        )

        # Also track daily + monthly cost for budget enforcement
        if cost_micro > 0:
            await self._track_cost(wrapper, user_id, cost_usd)

        # Abuse detection
        await self._record_for_abuse(wrapper, user_id)

    async def get_all_quotas_display(self, user_id: str, plan_code: str) -> dict:
        """
        Returns full quota status for UI display.
        {
          messages: {used, limit, remaining, pct},
          reasoning: {...},
          agent: {...},
          developer: {...},
        }
        """
        from services.plan_config import get_quotas, get_features, normalize_plan
        plan = normalize_plan(plan_code)
        quotas = get_quotas(plan)
        features = get_features(plan)
        usage = await self.get_usage(user_id)

        def build(field: str, limit: int, available: bool) -> dict:
            used = usage.get(field, 0)
            remaining = max(0, limit - used) if available else 0
            return {
                "used": used,
                "limit": limit,
                "remaining": remaining,
                "pct": round(used / limit * 100, 1) if limit > 0 else 100,
                "available": available,
                "at_limit": remaining == 0,
            }

        return {
            "plan": plan,
            "messages": build("messages", quotas.messages_per_month, True),
            "reasoning": build("reasoning", quotas.reasoning_per_month, features.reasoning_mode),
            "agent": build("agent_runs", quotas.agent_runs_per_month, features.agent_mode),
            "developer": build("dev_prompts", quotas.dev_prompts_per_month, features.developer_mode),
            "tokens": {
                "in": usage.get("tokens_in", 0),
                "out": usage.get("tokens_out", 0),
                "total": usage.get("tokens_in", 0) + usage.get("tokens_out", 0),
            },
            "cost_usd": round(usage.get("cost_micro_usd", 0) / 1_000_000, 6),
        }

    async def check_abuse(self, user_id: str, request_id: Optional[str] = None, ip_address: Optional[str] = None, device_hash: Optional[str] = None, db=None) -> tuple[bool, str]:
        """
        Returns (is_abusive: bool, reason: str).
        Uses the multi-signal RiskEngine for abuse detection.
        """
        from services.redis_client_wrapper import get_redis_wrapper
        from services.risk_engine import get_risk_engine, RiskContext, ACTION_ALLOW
        wrapper = get_redis_wrapper()
        key = _abuse_key(user_id)

        hourly = await wrapper.execute(
            lambda r: r.hget(key, "hourly_requests"),
            fallback_value=None,
            label="abuse_check",
        )
        count = int(hourly or 0)
        
        ctx = RiskContext(
            user_id=user_id,
            request_id=request_id,
            ip_address=ip_address,
            device_hash=device_hash,
            hourly_requests=count,
            is_spike=(count > ABUSE_SPIKE_THRESHOLD)
        )
        
        engine = get_risk_engine()
        result = await engine.assess_and_persist(ctx, db=db)
        
        if result.action != ACTION_ALLOW:
            return True, f"Risk score {result.risk_score} -> {result.action} ({', '.join(result.risk_factors)})"
            
        return False, ""

    # ── Private ────────────────────────────────────────────────

    async def _get_field(self, user_id: str, field: str) -> int:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        key = _month_key(user_id)
        val = await wrapper.execute(
            lambda r: r.hget(key, field),
            fallback_value=None,
            label="usage_hget",
        )
        return int(val or 0)

    async def _track_cost(self, wrapper, user_id: str, cost_usd: float) -> None:
        """Track daily + monthly cost for budget enforcement."""
        cost_micro = int(cost_usd * 1_000_000)
        day_key = _day_key_cost(user_id)
        month_key = _month_key_cost(user_id)
        try:
            pipe = wrapper.get_raw_client()
            if pipe:
                p = pipe.pipeline()
                p.incrbyfloat(day_key, cost_usd)
                p.expire(day_key, DAILY_COST_TTL)
                p.incrbyfloat(month_key, cost_usd)
                p.expire(month_key, USAGE_TTL_SECONDS)
                await asyncio.wait_for(p.execute(), timeout=0.2)
        except Exception as exc:
            logger.debug("Cost tracking error: %s", exc)

    async def _record_for_abuse(self, wrapper, user_id: str) -> None:
        """Increment hourly request counter for abuse detection."""
        key = _abuse_key(user_id)
        try:
            r = wrapper.get_raw_client()
            if r:
                p = r.pipeline()
                p.hincrby(key, "hourly_requests", 1)
                p.expire(key, ABUSE_WINDOW)
                await asyncio.wait_for(p.execute(), timeout=0.1)
        except Exception:
            pass  # abuse tracking failure must never break the request path

    async def get_daily_cost(self, user_id: str) -> float:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        val = await wrapper.execute(
            lambda r: r.get(_day_key_cost(user_id)),
            fallback_value=None,
            label="cost_day",
        )
        return float(val or 0)

    async def get_monthly_cost(self, user_id: str) -> float:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        val = await wrapper.execute(
            lambda r: r.get(_month_key_cost(user_id)),
            fallback_value=None,
            label="cost_month",
        )
        return float(val or 0)


# ── Singleton ──────────────────────────────────────────────────
_tracker: Optional[UsageTracker] = None


def get_usage_tracker() -> UsageTracker:
    global _tracker
    if _tracker is None:
        _tracker = UsageTracker()
    return _tracker
