import logging
import httpx
import os

logger = logging.getLogger("chaos_provider")

# Assume the application checks a feature flag or redis key for outage state
# If this was real infra-layer chaos, we'd use Kubernetes API to kill pods or AWS SSM to drop packets.
# Here we use application-layer fault injection via a dedicated endpoint.

CHAOS_API_URL = os.getenv("API_URL", "http://127.0.0.1:8000")

async def inject_provider_outage():
    """Tells the internal chaos endpoint to start dropping provider requests (simulating 502/Timeout)"""
    logger.warning("Simulating total LLM provider outage (502/Timeouts)")
    try:
        async with httpx.AsyncClient() as client:
            res = await client.post(f"{CHAOS_API_URL}/api/internal/chaos/provider-outage?enable=true")
            res.raise_for_status()
    except Exception as e:
        logger.error(f"Failed to inject provider outage: {e}")

async def restore_provider():
    """Restores the LLM provider state"""
    logger.info("Restoring LLM provider connectivity")
    try:
        async with httpx.AsyncClient() as client:
            res = await client.post(f"{CHAOS_API_URL}/api/internal/chaos/provider-outage?enable=false")
            res.raise_for_status()
    except Exception as e:
        logger.error(f"Failed to restore provider: {e}")
