from typing import Dict, Any, List
import logging
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

class SpendIntelligenceService:
    """
    AI Spend Intelligence.
    A standalone product capability that calculates margins, ROI, and routing economics.
    """
    
    def __init__(self, db_session):
        self.db = db_session
        
    async def get_org_roi_summary(self, org_id: str, days: int = 30) -> Dict[str, Any]:
        """Calculates total savings from cache hits and cheaper model routing."""
        # Mocked calculation
        total_spent = 1450.00
        baseline_cost = 4500.00 # What it would have cost using GPT-4o exclusively
        saved_via_cache = 850.00
        saved_via_routing = 2200.00
        
        return {
            "org_id": org_id,
            "period_days": days,
            "total_spend_usd": total_spent,
            "baseline_projected_cost_usd": baseline_cost,
            "total_savings_usd": saved_via_cache + saved_via_routing,
            "savings_breakdown": {
                "semantic_cache": saved_via_cache,
                "dynamic_routing": saved_via_routing
            },
            "roi_percentage": ((baseline_cost - total_spent) / total_spent) * 100 if total_spent > 0 else 0
        }
        
    async def get_margin_analysis(self, tenant_id: str) -> Dict[str, Any]:
        """Calculates our margin on this tenant (Cost to serve vs Billed revenue)."""
        cost_to_serve = 120.00
        billed_revenue = 500.00
        margin = billed_revenue - cost_to_serve
        
        return {
            "tenant_id": tenant_id,
            "cost_to_serve_usd": cost_to_serve,
            "billed_revenue_usd": billed_revenue,
            "gross_margin_usd": margin,
            "gross_margin_pct": (margin / billed_revenue) * 100 if billed_revenue > 0 else 0
        }
