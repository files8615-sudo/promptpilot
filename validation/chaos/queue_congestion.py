import logging
import httpx
import os

logger = logging.getLogger("chaos_queue")

CHAOS_API_URL = os.getenv("API_URL", "http://127.0.0.1:8000")

async def inject_queue_backpressure():
    """Simulates distributed queue congestion by locking worker semaphores or halting consumers."""
    logger.warning("Simulating Queue Congestion (Consumers Halted)")
    try:
        async with httpx.AsyncClient() as client:
            res = await client.post(f"{CHAOS_API_URL}/api/internal/chaos/queue-congestion?enable=true")
            res.raise_for_status()
    except Exception as e:
        logger.error(f"Failed to inject queue congestion: {e}")

async def relieve_queue():
    """Relieves the simulated queue backpressure."""
    logger.info("Relieving Queue Congestion")
    try:
        async with httpx.AsyncClient() as client:
            res = await client.post(f"{CHAOS_API_URL}/api/internal/chaos/queue-congestion?enable=false")
            res.raise_for_status()
    except Exception as e:
        logger.error(f"Failed to relieve queue: {e}")
