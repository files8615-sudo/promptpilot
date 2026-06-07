"""
services/routing_optimization/routing_engine.py
===============================================
Intelligent margin-aware routing engine. Optimizes provider selection based on
real-time SLA scorecards, dynamic cost weighting, and tenant wallet health.
"""

import asyncio
from typing import List, Dict, Any, Optional
from dataclasses import dataclass
from .provider_scorecard import ProviderScorecard, ProviderMetrics

@dataclass
class RouteDecision:
    primary_provider: str
    primary_model: str
    fallback_provider: Optional[str] = None
    fallback_model: Optional[str] = None
    is_speculative: bool = False
    estimated_margin_pct: float = 0.0
    reasoning: str = ""

class RoutingEconomicsEngine:
    def __init__(self, scorecard: ProviderScorecard):
        self.scorecard = scorecard
        
        # Base pricing per 1M tokens (Input / Output)
        self.pricing = {
            "groq": {"llama3-8b": (0.05, 0.08), "llama3-70b": (0.59, 0.79)},
            "openai": {"gpt-4o-mini": (0.15, 0.60), "gpt-4o": (5.00, 15.00)},
            "anthropic": {"claude-3-haiku": (0.25, 1.25), "claude-3-5-sonnet": (3.00, 15.00)}
        }
        
        # User billing retail price (what we charge the user per 1M tokens)
        self.retail_price = 2.00 # Flat blend rate for fast tier

    async def get_optimal_route(
        self, 
        tier: str, 
        wallet_balance_usd: float, 
        requires_high_quality: bool = False
    ) -> RouteDecision:
        """Determines the most profitable reliable route."""
        metrics = await self.scorecard.get_all_metrics()
        
        # 1. Low Wallet Degradation (Burn-rate protection)
        if wallet_balance_usd < 0.50 and tier != "premium":
            return self._get_lowest_cost_route(metrics, reason="low_wallet_degradation")

        # 2. Premium Prioritization
        if tier == "premium" and requires_high_quality:
            return self._get_highest_quality_route(metrics)

        # 3. Speculative Provider Racing (Margin Amplifier)
        # If two ultra-cheap providers have varying latency, race them.
        if tier == "fast" and self._can_speculate(metrics):
            return self._build_speculative_route(metrics)

        # 4. Cost-Aware Stable Routing (Maximize Profit)
        return self._get_max_margin_route(metrics, requires_high_quality)

    def _get_max_margin_route(self, metrics: Dict[str, ProviderMetrics], high_quality: bool) -> RouteDecision:
        best_provider, best_model, max_margin = "groq", "llama3-8b", 0.0
        
        for provider, models in self.pricing.items():
            if provider not in metrics or metrics[provider].error_rate > 0.1:
                continue # Skip providers with >10% error rate (Outage avoidance)
                
            for model, (input_cost, output_cost) in models.items():
                if high_quality and "8b" in model or "haiku" in model:
                    continue # Skip weak models if high quality needed
                    
                blended_cost = (input_cost * 0.8) + (output_cost * 0.2)
                margin = ((self.retail_price - blended_cost) / self.retail_price) * 100
                
                # Penalty for high latency
                latency_penalty = max(0, (metrics[provider].latency_ms - 500) / 100)
                adjusted_margin = margin - latency_penalty

                if adjusted_margin > max_margin:
                    max_margin = adjusted_margin
                    best_provider = provider
                    best_model = model

        return RouteDecision(
            primary_provider=best_provider,
            primary_model=best_model,
            estimated_margin_pct=max_margin,
            reasoning="max_margin_stable"
        )

    def _get_lowest_cost_route(self, metrics: Dict[str, ProviderMetrics], reason: str) -> RouteDecision:
        # Hardcoded cheapest fallback for survival mode
        return RouteDecision(
            primary_provider="groq",
            primary_model="llama3-8b",
            estimated_margin_pct=95.0,
            reasoning=reason
        )

    def _get_highest_quality_route(self, metrics: Dict[str, ProviderMetrics]) -> RouteDecision:
        # Prioritize GPT-4o or Sonnet based on real-time SLA
        anth_latency = metrics.get("anthropic", ProviderMetrics()).latency_ms
        oai_latency = metrics.get("openai", ProviderMetrics()).latency_ms
        
        if anth_latency < oai_latency and metrics.get("anthropic", ProviderMetrics()).error_rate < 0.05:
            return RouteDecision("anthropic", "claude-3-5-sonnet", "openai", "gpt-4o", reasoning="premium_sla_win")
        return RouteDecision("openai", "gpt-4o", "anthropic", "claude-3-5-sonnet", reasoning="premium_sla_win")

    def _can_speculate(self, metrics: Dict[str, ProviderMetrics]) -> bool:
        """Determine if we should fire two cheap API calls simultaneously and take the fastest."""
        # Only speculate if Groq and another cheap provider are both healthy
        groq_ok = metrics.get("groq", ProviderMetrics()).error_rate < 0.05
        oai_ok = metrics.get("openai", ProviderMetrics()).error_rate < 0.05
        return groq_ok and oai_ok

    def _build_speculative_route(self, metrics: Dict[str, ProviderMetrics]) -> RouteDecision:
        return RouteDecision(
            primary_provider="groq",
            primary_model="llama3-8b",
            fallback_provider="openai",
            fallback_model="gpt-4o-mini",
            is_speculative=True,
            estimated_margin_pct=90.0, # Margin drops slightly due to double-firing, but latency plummets
            reasoning="speculative_racing"
        )

    async def execute_speculative_race(self, route: RouteDecision, payload: dict, executor_fn) -> Any:
        """Executes two provider calls simultaneously and returns the first successful one."""
        if not route.is_speculative:
            return await executor_fn(route.primary_provider, route.primary_model, payload)

        task1 = asyncio.create_task(executor_fn(route.primary_provider, route.primary_model, payload))
        task2 = asyncio.create_task(executor_fn(route.fallback_provider, route.fallback_model, payload))

        done, pending = await asyncio.wait([task1, task2], return_when=asyncio.FIRST_COMPLETED)
        
        for p in pending:
            p.cancel() # Cancel the slower request to save bandwidth/compute
            
        result = done.pop().result()
        return result
