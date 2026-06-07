import logging
import threading
from typing import Any, Optional
from services.redis_client_wrapper import get_redis_wrapper

logger = logging.getLogger(__name__)

class RealtimeProfitabilityEngine:
    """
    Tracks real-time profitability, BYOK ratios, retry inflation, and cache savings.
    Keeps a thread-safe in-memory cache of provider margins to support synchronous hot-path lookups.
    """
    def __init__(self, redis_client=None):
        self._redis = redis_client
        self._lock = threading.Lock()
        # Initial baseline margins
        self._in_memory_margins = {
            "openai": 0.35,
            "anthropic": 0.30,
            "groq": 0.60,
            "gemini": 0.50,
        }

    def _get_client(self):
        if self._redis:
            return self._redis
        wrapper = get_redis_wrapper()
        if wrapper and wrapper.health.is_available:
            return wrapper.get_raw_client()
        return None

    async def record_request(
        self,
        provider: str,
        model: str,
        cost_usd: float,
        credits_charged: float,
        byok: bool,
        plan: str,
        cache_hit: bool,
        fallback_used: bool,
        retry_count: int,
    ) -> None:
        p = provider.lower().strip()
        r = self._get_client()
        if not r:
            # Fallback to local update
            self._update_local_margin(p, cost_usd, credits_charged, byok)
            return

        try:
            pipe = r.pipeline()
            # 1. BYOK vs Managed ratio
            if byok:
                pipe.incrby("profitability:byok_requests", 1)
            else:
                pipe.incrby("profitability:managed_requests", 1)

            # 2. Retry inflation
            pipe.incrby("profitability:total_requests", 1)
            pipe.incrby("profitability:total_attempts", 1 + retry_count)

            # 3. Fallback inflation
            if fallback_used:
                pipe.incrby("profitability:fallback_requests", 1)

            # 4. Profit by plan
            rev = (credits_charged / 10.0) if credits_charged > 0 else 0.0
            actual_cost = 0.0 if byok else cost_usd
            pipe.incrbyfloat(f"profitability:plan_revenue:{plan}", rev)
            pipe.incrbyfloat(f"profitability:plan_cost:{plan}", actual_cost)

            # 5. Cache-adjusted cost / savings
            if cache_hit:
                savings = cost_usd if cost_usd > 0 else 0.0015
                pipe.incrbyfloat("profitability:cache_savings_usd", savings)

            # 6. Provider specific costs/revenues for margin tracking
            pipe.incrbyfloat(f"profitability:provider_revenue:{p}", rev)
            pipe.incrbyfloat(f"profitability:provider_cost:{p}", actual_cost)
            
            await pipe.execute()

            # Async fetch updated provider margin and update in-memory cache
            await self._refresh_provider_margin(p)

        except Exception as exc:
            logger.debug("Failed to record request profitability: %s", exc)
            self._update_local_margin(p, cost_usd, credits_charged, byok)

    def _update_local_margin(self, provider: str, cost_usd: float, credits_charged: float, byok: bool):
        p = provider.lower().strip()
        with self._lock:
            if byok:
                margin = 1.0
            else:
                rev = credits_charged / 10.0
                if rev > 0:
                    margin = (rev - cost_usd) / rev
                else:
                    margin = 0.35  # baseline default
            current = self._in_memory_margins.get(p, 0.4)
            self._in_memory_margins[p] = 0.9 * current + 0.1 * margin

    async def _refresh_provider_margin(self, provider: str) -> None:
        r = self._get_client()
        if not r:
            return
        try:
            rev_raw = await r.get(f"profitability:provider_revenue:{provider}")
            cost_raw = await r.get(f"profitability:provider_cost:{provider}")
            
            rev = float(rev_raw) if rev_raw else 0.0
            cost = float(cost_raw) if cost_raw else 0.0
            
            if rev > 0:
                margin = (rev - cost) / rev
            else:
                margin = 0.35  # default
                
            with self._lock:
                self._in_memory_margins[provider] = max(0.01, min(1.0, margin))
        except Exception:
            pass

    def get_provider_margin_sync(self, provider: str) -> float:
        p = provider.lower().strip()
        with self._lock:
            return self._in_memory_margins.get(p, 0.35)

    async def get_metrics(self) -> dict:
        r = self._get_client()
        if not r:
            return {
                "byok_ratio": 0.0,
                "retry_inflation": 1.0,
                "fallback_count": 0,
                "cache_savings_usd": 0.0,
                "provider_margins": self._in_memory_margins.copy()
            }
        try:
            byok = int(await r.get("profitability:byok_requests") or 0)
            managed = int(await r.get("profitability:managed_requests") or 0)
            total_reqs = int(await r.get("profitability:total_requests") or 0)
            total_attempts = int(await r.get("profitability:total_attempts") or 0)
            fallback = int(await r.get("profitability:fallback_requests") or 0)
            savings = float(await r.get("profitability:cache_savings_usd") or 0.0)

            byok_ratio = byok / (byok + managed) if (byok + managed) > 0 else 0.0
            retry_inflation = total_attempts / total_reqs if total_reqs > 0 else 1.0

            margins = {}
            for p in ["openai", "anthropic", "groq", "gemini"]:
                rev_raw = await r.get(f"profitability:provider_revenue:{p}")
                cost_raw = await r.get(f"profitability:provider_cost:{p}")
                rev = float(rev_raw) if rev_raw else 0.0
                cost = float(cost_raw) if cost_raw else 0.0
                margins[p] = (rev - cost) / rev if rev > 0 else self.get_provider_margin_sync(p)

            return {
                "byok_requests": byok,
                "managed_requests": managed,
                "byok_ratio": round(byok_ratio, 4),
                "total_requests": total_reqs,
                "retry_inflation": round(retry_inflation, 4),
                "fallback_requests": fallback,
                "cache_savings_usd": round(savings, 6),
                "provider_margins": {k: round(v, 4) for k, v in margins.items()}
            }
        except Exception as exc:
            logger.warning("Failed to compile profitability metrics: %s", exc)
            return {
                "byok_ratio": 0.0,
                "retry_inflation": 1.0,
                "fallback_count": 0,
                "cache_savings_usd": 0.0,
                "provider_margins": self._in_memory_margins.copy()
            }

_engine_singleton = None

def get_profitability_engine(redis_client=None) -> RealtimeProfitabilityEngine:
    global _engine_singleton
    if _engine_singleton is None:
        _engine_singleton = RealtimeProfitabilityEngine(redis_client=redis_client)
    return _engine_singleton
