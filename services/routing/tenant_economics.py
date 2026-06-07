"""
Tenant Isolation Economics — Isolated economic telemetry and controls per org.
Prevents heavy organizations from distorting global routing weights or saturation scoring.
"""
from __future__ import annotations

import logging
import threading
from typing import Dict, Optional
from services.redis_client_wrapper import get_redis_wrapper

logger = logging.getLogger(__name__)

# Default limits per tenant/org if not explicitly configured
DEFAULT_ORG_MONTHLY_BUDGET = 500.0
DEFAULT_ORG_RETRY_BUDGET_HOURLY = 50
DEFAULT_ORG_PREMIUM_ESCALATION_CAP = 0.20

class TenantEconomicDomain:
    def __init__(self, org_id: str) -> None:
        self.org_id = org_id
        self.rolling_spend = 0.0
        self.retry_count = 0
        self.premium_escalations = 0
        self.total_requests = 0

    @property
    def premium_ratio(self) -> float:
        return self.premium_escalations / max(1, self.total_requests)

class TenantEconomics:
    """
    Manages tenant budget domains. Tracks and separates:
      - Rolling spend budgets
      - Retry quotas
      - Premium model routing counts
      - Cache weight influence factor (0.0 to 1.0)
    """
    def __init__(self, redis_client=None) -> None:
        self._redis = redis_client
        self._lock = threading.Lock()
        self._local_domains: Dict[str, TenantEconomicDomain] = {}

    def _get_client(self):
        if self._redis:
            return self._redis
        wrapper = get_redis_wrapper()
        if wrapper and wrapper.health.is_available:
            return wrapper.get_raw_client()
        return None

    def record_request(
        self,
        org_id: Optional[str],
        cost_usd: float,
        is_premium: bool,
        is_retry: bool,
    ) -> None:
        """
        Record request synchronously in memory (HOT PATH).
        """
        if not org_id:
            return
        with self._lock:
            dom = self._local_domains.setdefault(org_id, TenantEconomicDomain(org_id))
            dom.rolling_spend += cost_usd
            dom.total_requests += 1
            if is_premium:
                dom.premium_escalations += 1
            if is_retry:
                dom.retry_count += 1

    async def record_request_async(
        self,
        org_id: Optional[str],
        cost_usd: float,
        is_premium: bool,
        is_retry: bool,
    ) -> None:
        """
        Record request asynchronously in Redis (COLD PATH).
        """
        if not org_id:
            return
        r = self._get_client()
        if not r:
            return
        try:
            pipe = r.pipeline()
            key = f"tenant_economics:{org_id}"
            pipe.hincrbyfloat(key, "rolling_spend", cost_usd)
            pipe.hincrby(key, "total_requests", 1)
            if is_premium:
                pipe.hincrby(key, "premium_escalations", 1)
            if is_retry:
                pipe.hincrby(key, "retry_count", 1)
            pipe.expire(key, 86400)
            await pipe.execute()
        except Exception as exc:
            logger.debug("Failed async record of tenant request in Redis (silently continuing): %s", exc)

    def is_org_within_limits_sync(self, org_id: Optional[str]) -> bool:
        """
        Returns True if organization is within monthly spend limits and retry budgets.
        """
        if not org_id:
            return True

        with self._lock:
            dom = self._local_domains.get(org_id)
            if not dom:
                return True
            # Enforce strict economic budget bounds
            if dom.rolling_spend >= DEFAULT_ORG_MONTHLY_BUDGET:
                logger.warning("Org %s has exceeded economic spend cap (spend=%.2f >= %.2f)", org_id, dom.rolling_spend, DEFAULT_ORG_MONTHLY_BUDGET)
                return False
            if dom.retry_count >= DEFAULT_ORG_RETRY_BUDGET_HOURLY:
                logger.warning("Org %s has exhausted hourly retry quota (retries=%d >= %d)", org_id, dom.retry_count, DEFAULT_ORG_RETRY_BUDGET_HOURLY)
                return False
        return True

    def get_org_influence_factor_sync(self, org_id: Optional[str]) -> float:
        """
        Prevents a single tenant from dominating global cache routing or dynamic weights.
        Returns a factor in range [0.1, 1.0]. High traffic orgs get throttled influence.
        """
        if not org_id:
            return 1.0

        with self._lock:
            dom = self._local_domains.get(org_id)
            if not dom or dom.total_requests < 100:
                return 1.0
            # Scaling down factor when traffic is heavy
            if dom.total_requests > 1000:
                return 0.1
            if dom.total_requests > 500:
                return 0.3
            return 0.6

_economics_instance: Optional[TenantEconomics] = None

def get_tenant_economics() -> TenantEconomics:
    global _economics_instance
    if _economics_instance is None:
        _economics_instance = TenantEconomics()
    return _economics_instance
