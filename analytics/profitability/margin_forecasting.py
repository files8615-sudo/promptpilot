"""
analytics/profitability/margin_forecasting.py
=============================================
Calculates profit per request, cache amplification savings, and tracks 
org-level profitability based on dynamic provider costs.
"""

from typing import Dict, List

class ProfitabilityAnalyticsEngine:
    def __init__(self, db_session):
        self.db = db_session
        self.retail_price_per_1m = 2.00 # Flat rate charged to users

    async def calculate_request_margin(
        self, 
        provider: str, 
        model: str, 
        input_tokens: int, 
        output_tokens: int,
        cache_hit: bool
    ) -> float:
        """Calculates the gross margin % for a single inference request."""
        # 100% margin if served from Semantic Cache
        if cache_hit:
            return 100.0

        provider_costs = {
            "groq": {"llama3-8b": (0.05, 0.08), "llama3-70b": (0.59, 0.79)},
            "openai": {"gpt-4o-mini": (0.15, 0.60), "gpt-4o": (5.00, 15.00)},
            "anthropic": {"claude-3-haiku": (0.25, 1.25), "claude-3-5-sonnet": (3.00, 15.00)}
        }

        costs = provider_costs.get(provider, {}).get(model)
        if not costs:
            return 0.0 # Unknown model, assume zero margin

        cgs_input = (input_tokens / 1_000_000) * costs[0]
        cgs_output = (output_tokens / 1_000_000) * costs[1]
        total_cgs = cgs_input + cgs_output

        retail_revenue = ((input_tokens + output_tokens) / 1_000_000) * self.retail_price_per_1m

        if retail_revenue <= 0:
            return 0.0

        margin_pct = ((retail_revenue - total_cgs) / retail_revenue) * 100
        return round(margin_pct, 2)

    async def generate_org_profitability_report(self, org_id: str, days: int = 30) -> Dict:
        """Generates a comprehensive margin report for a specific tenant org."""
        # Stubbed analytical aggregation
        return {
            "org_id": org_id,
            "period_days": days,
            "total_requests": 45000,
            "cache_hit_rate_pct": 32.5,
            "cache_savings_usd": 12.45,
            "provider_cgs_usd": 4.10,
            "retail_revenue_usd": 38.00,
            "blended_margin_pct": 89.2,
            "downgrade_frequency_pct": 2.1 # % of requests routed to a cheaper model due to wallet health
        }

    async def detect_burn_rate_anomalies(self) -> List[Dict]:
        """Identifies orgs whose token consumption has spiked, threatening margin."""
        # Stubbed anomaly detection logic
        return [
            {"org_id": "org_ab12", "current_burn_usd_per_hr": 2.50, "historical_avg": 0.10, "action": "route_degrade"}
        ]
