import asyncio
import logging
from typing import List, Callable, Awaitable
from .provider_outage import inject_provider_outage, restore_provider
from .queue_congestion import inject_queue_backpressure, relieve_queue

logger = logging.getLogger("chaos_orchestrator")
logger.setLevel(logging.INFO)

class ChaosOrchestrator:
    """Coordinates distributed failure scenarios during load tests to measure MTTR."""
    
    def __init__(self):
        self.active_experiments = []
        
    async def execute_scenario(self, name: str, duration_sec: int, setup_fn: Callable, teardown_fn: Callable):
        """Executes a chaos experiment and ensures rollback."""
        logger.info(f"🚀 Starting Chaos Scenario: {name} for {duration_sec}s")
        self.active_experiments.append(name)
        
        try:
            await setup_fn()
            await asyncio.sleep(duration_sec)
        except Exception as e:
            logger.error(f"Error during {name}: {e}")
        finally:
            logger.info(f"🛑 Terminating Chaos Scenario: {name} (Rollback)")
            await teardown_fn()
            self.active_experiments.remove(name)

    async def run_global_drill(self):
        """Runs the entire global failure drill sequence."""
        # 1. 30 second LLM provider outage
        await self.execute_scenario(
            "Cascade Provider Outage", 30, 
            inject_provider_outage, restore_provider
        )
        
        # Give system time to stabilize
        await asyncio.sleep(10)
        
        # 2. 45 second Queue Backpressure
        await self.execute_scenario(
            "Distributed Queue Congestion", 45,
            inject_queue_backpressure, relieve_queue
        )
        
        logger.info("✅ Global Chaos Drill Completed Successfully.")

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    orchestrator = ChaosOrchestrator()
    asyncio.run(orchestrator.run_global_drill())
