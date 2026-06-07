import logging
import asyncio
from typing import Optional, AsyncGenerator
from contextlib import asynccontextmanager
from pydantic import BaseModel, Field
from redis.asyncio import Redis

logger = logging.getLogger(__name__)


class ProviderOutageSimulationError(Exception):
    """Exception raised when a provider outage is simulated."""
    pass


class SimulationProfile(BaseModel):
    """Configuration for a tenant's active simulation sandbox."""
    is_active: bool = Field(default=False, description="Whether the sandbox simulation is currently active.")
    latency_ms: Optional[int] = Field(default=None, description="Latency to inject into requests in milliseconds.")
    provider_outage: bool = Field(default=False, description="Simulate an AI provider outage.")
    token_explosion_multiplier: Optional[float] = Field(default=None, description="Multiplier to artificially inflate token counts.")


class SimulationStudio:
    """
    What-if Simulation Sandbox backend for safely forking traffic and simulating adverse conditions.
    Stores and retrieves simulation profiles from Redis.
    """
    
    def __init__(self, redis_client: Redis, prefix: str = "sandbox:sim:"):
        self.redis = redis_client
        self.prefix = prefix

    def _get_key(self, tenant_id: str) -> str:
        return f"{self.prefix}{tenant_id}"

    async def get_profile(self, tenant_id: str) -> SimulationProfile:
        """Retrieve the active simulation profile for a tenant from Redis."""
        try:
            data = await self.redis.get(self._get_key(tenant_id))
            if data:
                return SimulationProfile.model_validate_json(data)
            return SimulationProfile()
        except Exception as e:
            logger.error(f"Failed to retrieve simulation profile for tenant {tenant_id}: {e}", exc_info=True)
            # Default to no simulation on error to not block production traffic
            return SimulationProfile()

    async def set_profile(self, tenant_id: str, profile: SimulationProfile) -> None:
        """Store a simulation profile for a tenant in Redis."""
        try:
            await self.redis.set(self._get_key(tenant_id), profile.model_dump_json())
            logger.info(f"Successfully updated simulation profile for tenant {tenant_id}: {profile}")
        except Exception as e:
            logger.error(f"Failed to set simulation profile for tenant {tenant_id}: {e}", exc_info=True)
            raise

    async def clear_profile(self, tenant_id: str) -> None:
        """Clear any active simulation profile for a tenant."""
        try:
            await self.redis.delete(self._get_key(tenant_id))
            logger.info(f"Cleared simulation profile for tenant {tenant_id}")
        except Exception as e:
            logger.error(f"Failed to clear simulation profile for tenant {tenant_id}: {e}", exc_info=True)

    async def simulate_latency(self, tenant_id: str) -> None:
        """Simulate latency spikes for a tenant if configured in their profile."""
        profile = await self.get_profile(tenant_id)
        if profile.is_active and profile.latency_ms:
            logger.info(f"[Sandbox] Injecting {profile.latency_ms}ms latency for tenant {tenant_id}")
            await asyncio.sleep(profile.latency_ms / 1000.0)

    async def simulate_provider_outage(self, tenant_id: str) -> None:
        """Simulate a provider outage (e.g. OpenAI/Anthropic downtime) for a tenant."""
        profile = await self.get_profile(tenant_id)
        if profile.is_active and profile.provider_outage:
            logger.warning(f"[Sandbox] Simulating AI provider outage for tenant {tenant_id}")
            raise ProviderOutageSimulationError(f"Simulated provider outage triggered for tenant {tenant_id}.")

    async def simulate_token_explosion(self, tenant_id: str, original_tokens: int) -> int:
        """Artificially inflate the number of tokens to simulate runaway generation or large prompts."""
        profile = await self.get_profile(tenant_id)
        if profile.is_active and profile.token_explosion_multiplier and profile.token_explosion_multiplier > 1.0:
            inflated_tokens = int(original_tokens * profile.token_explosion_multiplier)
            logger.info(f"[Sandbox] Token explosion simulated for tenant {tenant_id}: "
                        f"{original_tokens} -> {inflated_tokens} tokens")
            return inflated_tokens
        return original_tokens

    @asynccontextmanager
    async def sandbox_context(self, tenant_id: str) -> AsyncGenerator[None, None]:
        """
        Safely fork traffic into a sandbox context.
        Applies latency and provider outage simulations automatically before yielding.
        """
        try:
            await self.simulate_latency(tenant_id)
            await self.simulate_provider_outage(tenant_id)
            yield
        except ProviderOutageSimulationError:
            # Re-raise the specific simulation error so the caller can handle it gracefully if needed
            raise
        except Exception as e:
            logger.error(f"[Sandbox] Unexpected error in sandbox context for tenant {tenant_id}: {e}", exc_info=True)
            raise
