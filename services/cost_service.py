from __future__ import annotations

import json
import logging
import os
from typing import Dict, Optional
from decimal import Decimal
from datetime import datetime

from services.redis_client_wrapper import get_redis_wrapper

logger = logging.getLogger(__name__)


DEFAULT_MODEL_RATES = {
    # USD per 1k tokens
    "gpt-4": 0.06,
    "gpt-4o": 0.03,
    "gpt-3.5": 0.002,
    "gpt-3.5-turbo": 0.002,
}


def _load_model_rates() -> Dict[str, float]:
    raw = os.getenv("MODEL_COSTS_JSON")
    if not raw:
        return DEFAULT_MODEL_RATES
    try:
        data = json.loads(raw)
        # normalize to float
        return {k: float(v) for k, v in data.items()}
    except Exception:
        logger.exception("Invalid MODEL_COSTS_JSON; using defaults")
        return DEFAULT_MODEL_RATES


MODEL_RATES = _load_model_rates()


class CostService:
    """Real-time cost tracking and budget enforcement using Redis for counters

    Redis keys (per month):
      tenant:cost:{YYYYMM}:{tenant_id} -> value in cents (or float USD)
      user:cost:{YYYYMM}:{user_id}
      tenant:budget:{tenant_id} -> USD budget override
    """

    def __init__(self):
        self.redis = get_redis_wrapper()
        self.default_budget = float(os.getenv("DEFAULT_TENANT_BUDGET_USD", "100.0"))

    def estimate_cost(self, model: str, tokens: int) -> float:
        rate = MODEL_RATES.get(model, MODEL_RATES.get(model.split("-")[0], 0.01))
        # cost = tokens/1000 * rate
        return float(Decimal(tokens) / Decimal(1000) * Decimal(rate))

    async def increment_cost(self, tenant_id: Optional[str], user_id: Optional[str], model: str, tokens: int) -> float:
        """Increment real-time counters and return the estimated cost recorded."""
        cost = self.estimate_cost(model, tokens)
        month = datetime.utcnow().strftime("%Y%m")
        try:
            # store float USD value; redis wrapper handles fallback
            tenant_key = f"tenant:cost:{month}:{tenant_id}"
            user_key = f"user:cost:{month}:{user_id}"
            await self.redis.execute(lambda r: r.incrbyfloat(tenant_key, cost), fallback_value=None)
            await self.redis.execute(lambda r: r.incrbyfloat(user_key, cost), fallback_value=None)
        except Exception:
            logger.exception("Failed to increment cost counters in Redis")
        return cost

    async def get_monthly_usage(self, tenant_id: Optional[str]) -> float:
        month = datetime.utcnow().strftime("%Y%m")
        key = f"tenant:cost:{month}:{tenant_id}"
        try:
            val = await self.redis.execute(lambda r: r.get(key), fallback_value=None)
            if val is None:
                return 0.0
            if isinstance(val, bytes):
                val = val.decode("utf-8")
            return float(val)
        except Exception:
            logger.exception("Failed to read monthly usage from Redis")
            return 0.0

    async def get_budget(self, tenant_id: Optional[str]) -> float:
        key = f"tenant:budget:{tenant_id}"
        try:
            val = await self.redis.execute(lambda r: r.get(key), fallback_value=None)
            if not val:
                return self.default_budget
            if isinstance(val, bytes):
                val = val.decode("utf-8")
            return float(val)
        except Exception:
            logger.exception("Failed to read tenant budget from Redis")
            return self.default_budget

    async def enforce_budget(self, tenant_id: Optional[str], user_id: Optional[str], estimated_cost: float) -> Dict[str, object]:
        """Check budget and return action:
           {allowed: bool, action: 'none'|'downgrade'|'stop', reason: str, downgrade_to: Optional[str]}
        """
        usage = await self.get_monthly_usage(tenant_id)
        budget = await self.get_budget(tenant_id)
        projected = usage + estimated_cost
        if projected > budget:
            # choose downgrade if possible, else stop
            # find cheapest model available
            cheapest = min(MODEL_RATES.items(), key=lambda kv: kv[1])[0]
            # if cheapest is same as current, stop
            return {"allowed": False, "action": "downgrade", "reason": "budget_exceeded", "downgrade_to": cheapest}
        return {"allowed": True, "action": "none", "reason": "within_budget", "downgrade_to": None}


# Singleton
_cost_service: Optional[CostService] = None


def get_cost_service() -> CostService:
    global _cost_service
    if _cost_service is None:
        _cost_service = CostService()
    return _cost_service
