"""
autonomous_orchestration/scheduler/token_economics.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Token economics engine for per-tenant, per-workflow budget enforcement.

Token budgets are the primary mechanism for cost control and fairness in the
execution layer. Every LLM call costs tokens. Every provider has a cost multiplier.
When a workflow exhausts its budget, it yields (pauses) rather than being killed —
the workflow resumes when the budget is replenished or when an SRE grants an override.

Token Replenishment:
  - Each tenant has a configured token refill rate (tokens/second)
  - Refill is implemented via Redis TTL + INCR in a background loop
  - Enterprise tenants: 10,000 tokens/sec refill
  - Standard tenants:   1,000 tokens/sec refill
  - Free tenants:       100 tokens/sec refill

Provider Cost Multipliers (tokens per 1000 output tokens):
  GPT-4:      10.0   (most expensive)
  Claude-3.7: 9.0
  Gemini-Pro: 8.0
  GPT-3.5:    2.0    (cheapest)
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class TenantTier(str, Enum):
    ENTERPRISE = "enterprise"
    STANDARD   = "standard"
    FREE       = "free"


# Provider cost multipliers (tokens per 1k output tokens, normalized)
PROVIDER_COST_MULTIPLIER: Dict[str, float] = {
    "openai/gpt-4":        10.0,
    "openai/gpt-4o":        8.0,
    "openai/gpt-3.5-turbo": 2.0,
    "anthropic/claude-3.7": 9.0,
    "anthropic/claude-3.5": 7.0,
    "google/gemini-pro":    8.0,
    "google/gemini-flash":  3.0,
    "default":              5.0,
}

# Refill rates per tenant tier (tokens/second)
TIER_REFILL_RATE: Dict[TenantTier, float] = {
    TenantTier.ENTERPRISE: 10_000.0,
    TenantTier.STANDARD:    1_000.0,
    TenantTier.FREE:          100.0,
}

# Default budgets per tier (tokens per workflow)
TIER_DEFAULT_BUDGET: Dict[TenantTier, int] = {
    TenantTier.ENTERPRISE: 10_000_000,
    TenantTier.STANDARD:    1_000_000,
    TenantTier.FREE:          100_000,
}


@dataclass
class TokenConsumptionRecord:
    workflow_id: str
    node_id: str
    provider: str
    raw_tokens: int
    cost_multiplier: float
    effective_tokens: int
    remaining_budget: int
    consumed_at: float = field(default_factory=time.time)


class TokenEconomicsEngine:
    """
    Per-tenant, per-workflow token budget enforcement engine.

    Usage::

        engine = TokenEconomicsEngine(redis_client)
        await engine.init_budget("wf-1", tenant_id="t-1", budget=1_000_000)
        approved = await engine.charge(
            workflow_id="wf-1",
            node_id="node-3",
            provider="anthropic/claude-3.7",
            output_tokens=500,
        )
        if not approved:
            # Pause the workflow
    """

    BUDGET_KEY   = "tokens:budget:{workflow_id}"
    CONSUMED_KEY = "tokens:consumed:{workflow_id}"
    REFILL_KEY   = "tokens:refill:{tenant_id}"
    HISTORY_KEY  = "tokens:history:{workflow_id}"

    def __init__(self, redis_client=None):
        self._redis = redis_client
        self._history: List[TokenConsumptionRecord] = []

    async def init_budget(
        self,
        workflow_id: str,
        tenant_id: str,
        budget: Optional[int] = None,
        tier: TenantTier = TenantTier.STANDARD,
    ) -> int:
        """
        Initialize token budget for a workflow.
        Returns the assigned budget.
        """
        assigned = budget or TIER_DEFAULT_BUDGET[tier]
        if self._redis:
            key = self.BUDGET_KEY.format(workflow_id=workflow_id)
            await self._redis.set(key, assigned, ex=86400)
        logger.debug(f"TokenEconomics: init budget={assigned:,} for {workflow_id}")
        return assigned

    async def charge(
        self,
        workflow_id: str,
        node_id: str,
        provider: str,
        output_tokens: int,
    ) -> bool:
        """
        Charge tokens for a provider call.
        Returns True if approved (budget sufficient), False if exhausted.

        The effective token cost = output_tokens × provider_cost_multiplier / 1000
        """
        multiplier = PROVIDER_COST_MULTIPLIER.get(provider, PROVIDER_COST_MULTIPLIER["default"])
        effective_tokens = max(1, int(output_tokens * multiplier / 1000))

        if self._redis is None:
            return True  # Fail-open without Redis

        key = self.BUDGET_KEY.format(workflow_id=workflow_id)
        try:
            remaining = await self._redis.decrby(key, effective_tokens)
            if remaining < 0:
                # Restore to 0 (don't allow negative)
                await self._redis.set(key, 0, keepttl=True)
                logger.warning(
                    f"TokenEconomics: Budget EXHAUSTED for {workflow_id} "
                    f"(tried to charge {effective_tokens} tokens)"
                )
                record = TokenConsumptionRecord(
                    workflow_id=workflow_id,
                    node_id=node_id,
                    provider=provider,
                    raw_tokens=output_tokens,
                    cost_multiplier=multiplier,
                    effective_tokens=effective_tokens,
                    remaining_budget=0,
                )
                self._history.append(record)
                return False

            record = TokenConsumptionRecord(
                workflow_id=workflow_id,
                node_id=node_id,
                provider=provider,
                raw_tokens=output_tokens,
                cost_multiplier=multiplier,
                effective_tokens=effective_tokens,
                remaining_budget=remaining,
            )
            self._history.append(record)
            logger.debug(
                f"TokenEconomics: Charged {effective_tokens} tokens "
                f"(remaining: {remaining:,}) for {workflow_id}/{node_id}"
            )
            return True

        except Exception as exc:
            logger.error(f"TokenEconomics.charge failed: {exc}")
            return True  # Fail-open

    async def get_balance(self, workflow_id: str) -> int:
        """Return current token balance for a workflow."""
        if self._redis is None:
            return 999_999_999
        try:
            val = await self._redis.get(self.BUDGET_KEY.format(workflow_id=workflow_id))
            return max(0, int(val)) if val else 0
        except Exception:
            return 0

    async def grant_override(self, workflow_id: str, additional_tokens: int) -> int:
        """
        Grant additional tokens to a paused workflow (SRE override).
        Returns new balance.
        """
        if self._redis is None:
            return 0
        key = self.BUDGET_KEY.format(workflow_id=workflow_id)
        try:
            new_balance = await self._redis.incrby(key, additional_tokens)
            logger.info(
                f"TokenEconomics: SRE override +{additional_tokens:,} tokens "
                f"for {workflow_id} (new balance: {new_balance:,})"
            )
            return new_balance
        except Exception as exc:
            logger.error(f"TokenEconomics.grant_override failed: {exc}")
            return 0

    async def start_refill_loop(
        self,
        tenant_id: str,
        workflow_id: str,
        tier: TenantTier = TenantTier.STANDARD,
        max_budget: int = 1_000_000,
    ) -> None:
        """
        Background token refill loop for a running workflow.
        Refills tokens at the tenant's tier rate every second.
        """
        rate = TIER_REFILL_RATE[tier]
        key = self.BUDGET_KEY.format(workflow_id=workflow_id)
        logger.debug(f"TokenEconomics: Refill loop started [{tenant_id}/{workflow_id}] rate={rate}/s")
        while True:
            await asyncio.sleep(1.0)
            if self._redis is None:
                continue
            try:
                current = await self._redis.get(key)
                if current is None:
                    break  # Workflow no longer exists
                current_val = int(current)
                if current_val < max_budget:
                    add = min(int(rate), max_budget - current_val)
                    await self._redis.incrby(key, add)
            except Exception:
                pass

    def get_consumption_history(self, workflow_id: str) -> List[Dict[str, Any]]:
        """Return token consumption history for a workflow."""
        return [
            {
                "node_id": r.node_id,
                "provider": r.provider,
                "raw_tokens": r.raw_tokens,
                "effective_tokens": r.effective_tokens,
                "remaining_budget": r.remaining_budget,
                "consumed_at": r.consumed_at,
            }
            for r in self._history
            if r.workflow_id == workflow_id
        ]
