"""
Economic Scheduler
------------------
Integrates with the DistributedScheduler and TokenEconomicsEngine to enforce 
cost-aware orchestration and economic congestion pricing across global regions.
"""
import logging
import time
from typing import Dict, Any, Optional
from autonomous_orchestration.economics.inference_arbitrage_engine import InferenceArbitrageEngine, ArbitrageOpportunity
from autonomous_orchestration.economics.provider_marketplace import ProviderMarketplace

logger = logging.getLogger(__name__)

class EconomicScheduler:
    def __init__(self, redis_client=None, nats_client=None):
        self._redis = redis_client
        self._nats = nats_client
        self.arbitrage_engine = InferenceArbitrageEngine()
        self.marketplace = ProviderMarketplace()
        
    async def calculate_congestion_pricing(self, region: str, base_cost: float) -> float:
        """
        Calculate dynamic congestion pricing multiplier based on regional load.
        If a region is experiencing heavy load, execution cost increases, incentivizing 
        spatially distributed routing to cheaper regions.
        """
        if not self._redis:
            return base_cost
            
        try:
            # Query regional queue depth
            queue_depth = await self._redis.zcard(f"scheduler:queue:standard") or 0
            # Query regional CPU telemetry (stored in Redis or NATS state)
            cpu_val = await self._redis.get(f"telemetry:regional:cpu:{region}")
            cpu_percent = float(cpu_val) if cpu_val else 50.0
            
            multiplier = 1.0
            if cpu_percent > 80.0:
                multiplier += 0.5  # 50% premium for overloaded regions
            if queue_depth > 100:
                multiplier += 0.3  # 30% premium for high queue backlog
                
            logger.debug(f"Congestion pricing for region {region}: CPU={cpu_percent}%, Multiplier={multiplier:.2f}")
            return base_cost * multiplier
        except Exception as exc:
            logger.error(f"Failed to calculate congestion pricing: {exc}")
            return base_cost

    async def schedule_with_economics(self, workflow_id: str, tenant_id: str, model_class: str, max_latency_ms: float, budget: int) -> Optional[ArbitrageOpportunity]:
        """
        Finds the most cost-effective provider and region matching the workflow's constraints,
        applying dynamic congestion pricing and reputation checks.
        """
        # 1. Get arbitrage options matching constraints
        opportunities = self.arbitrage_engine.find_arbitrage_opportunities(model_class, max_latency_ms)
        if not opportunities:
            logger.warning(f"No execution opportunities found matching latency limit of {max_latency_ms}ms")
            return None
            
        # 2. Filter options based on reputation scores from the Marketplace
        reliable_providers = self.marketplace.get_reliable_providers(min_reputation=0.75)
        filtered_opportunities = [o for o in opportunities if o.provider_id in reliable_providers or o.provider_id == "azure/gpt-4o"]
        
        if not filtered_opportunities:
            # Fall back to raw options if marketplace constraints are too strict
            filtered_opportunities = opportunities
            
        best_opportunity = None
        lowest_cost = float('inf')
        
        # 3. Apply congestion pricing dynamically to each region option
        for opp in filtered_opportunities:
            actual_cost = await self.calculate_congestion_pricing(opp.region, opp.cost_per_1k_tokens)
            
            # Verify if this matches the token budget constraints
            if actual_cost * 1000 <= budget:
                if actual_cost < lowest_cost:
                    lowest_cost = actual_cost
                    best_opportunity = opp
                    
        if best_opportunity:
            # Commit the spot trade
            self.arbitrage_engine.execute_spot_trade(workflow_id, best_opportunity)
            logger.info(f"Economic scheduler allocated wf {workflow_id} to {best_opportunity.provider_id} in {best_opportunity.region} (cost: {lowest_cost:.4f})")
            
        return best_opportunity
