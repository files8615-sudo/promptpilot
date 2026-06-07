import asyncio
import logging
from typing import AsyncGenerator, Dict, Any

logger = logging.getLogger(__name__)

class EdgeProvisioner:
    async def provision_edge_node(self, region: str, capacity_units: int) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Simulates provisioning a serverless edge LLM node and yields status updates.
        """
        logger.info(f"Starting provisioning for edge node in region {region} with capacity {capacity_units} units")
        
        yield {"region": region, "status": "provisioning", "message": "Allocating edge compute resources..."}
        await asyncio.sleep(1.0)
        logger.info(f"[{region}] Edge node provisioning resources...")
        
        yield {"region": region, "status": "warming_up", "message": "Loading model weights into edge memory..."}
        await asyncio.sleep(1.0)
        logger.info(f"[{region}] Edge node warming up...")
        
        logger.info(f"[{region}] Successfully provisioned and activated edge node.")
        yield {"region": region, "status": "active", "message": "Edge node is active and ready to accept traffic."}
