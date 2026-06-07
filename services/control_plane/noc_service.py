import json
import logging
from typing import Optional, Dict, Any
from redis.asyncio import Redis

from .heartbeat import async_get_heartbeat_age_seconds
from services.ops.operational_health import OperationalHealthScorer

logger = logging.getLogger(__name__)

class NOCService:
    """
    Network Operations Center (NOC) Service for the Runtime Control Center.
    Handles operational interventions like freezing providers, draining queues,
    and triggering chaos engineering scenarios.
    """

    def __init__(self, redis_client: Redis):
        self.redis = redis_client
        self.provider_freeze_prefix = "noc:freeze:provider"
        self.pubsub_channel = "noc:events"

    async def freeze_provider(self, provider_id: str, tenant_id: Optional[str] = None) -> bool:
        """
        Freezes a provider globally or for a specific tenant.
        """
        try:
            key = f"{self.provider_freeze_prefix}:{provider_id}"
            if tenant_id:
                key = f"{key}:tenant:{tenant_id}"
                
            logger.info("Freezing provider %s (Tenant: %s)", provider_id, tenant_id or 'ALL')
            
            # Set a key in Redis to indicate the provider is frozen.
            await self.redis.set(key, "frozen")
            
            # Publish event to notify active workers
            event_payload = {
                "event": "PROVIDER_FROZEN",
                "provider_id": provider_id,
                "tenant_id": tenant_id
            }
            await self.redis.publish(self.pubsub_channel, json.dumps(event_payload))
            return True
        except Exception as e:
            logger.error("Failed to freeze provider %s: %s", provider_id, str(e), exc_info=True)
            raise RuntimeError(f"Could not freeze provider {provider_id}") from e

    async def unfreeze_provider(self, provider_id: str, tenant_id: Optional[str] = None) -> bool:
        """
        Unfreezes a previously frozen provider.
        """
        try:
            key = f"{self.provider_freeze_prefix}:{provider_id}"
            if tenant_id:
                key = f"{key}:tenant:{tenant_id}"
                
            logger.info("Unfreezing provider %s (Tenant: %s)", provider_id, tenant_id or 'ALL')
            
            deleted_count = await self.redis.delete(key)
            
            if deleted_count > 0:
                event_payload = {
                    "event": "PROVIDER_UNFROZEN",
                    "provider_id": provider_id,
                    "tenant_id": tenant_id
                }
                await self.redis.publish(self.pubsub_channel, json.dumps(event_payload))
                return True
            else:
                logger.warning("Provider %s was not frozen (Tenant: %s)", provider_id, tenant_id or 'ALL')
                return False
        except Exception as e:
            logger.error("Failed to unfreeze provider %s: %s", provider_id, str(e), exc_info=True)
            raise RuntimeError(f"Could not unfreeze provider {provider_id}") from e

    async def drain_queues(self, tenant_id: Optional[str] = None) -> bool:
        """
        Publishes a drain event to Redis pubsub to gracefully drain processing queues.
        """
        try:
            logger.info("Draining queues for Tenant: %s", tenant_id or 'ALL')
            
            event_payload = {
                "event": "DRAIN_QUEUES",
                "tenant_id": tenant_id
            }
            subscribers = await self.redis.publish(self.pubsub_channel, json.dumps(event_payload))
            logger.info("Drain event published to %d subscribers", subscribers)
            return True
        except Exception as e:
            logger.error("Failed to publish drain queues event: %s", str(e), exc_info=True)
            raise RuntimeError("Could not publish drain queues event") from e

    async def trigger_chaos_test(self, scenario: str, target: str) -> bool:
        """
        Triggers a chaos engineering scenario on a specific target.
        """
        try:
            logger.warning("TRIGGERING CHAOS TEST: Scenario '%s' on Target '%s'", scenario, target)
            
            # Record the chaos event in Redis for audit/monitoring
            audit_key = f"noc:chaos:active:{target}"
            chaos_payload = {
                "scenario": scenario,
                "target": target,
                "status": "triggered"
            }
            # Set with an expiration to prevent permanent chaos state (e.g., 5 minutes)
            await self.redis.setex(audit_key, 300, json.dumps(chaos_payload))
            
            # Publish chaos event to active workers
            event_payload = {
                "event": "CHAOS_TRIGGERED",
                "scenario": scenario,
                "target": target
            }
            await self.redis.publish(self.pubsub_channel, json.dumps(event_payload))
            
            return True
        except Exception as e:
            logger.error("Failed to trigger chaos test '%s' on '%s': %s", scenario, target, str(e), exc_info=True)
            raise RuntimeError(f"Could not trigger chaos test '{scenario}'") from e

    async def get_noc_status(self) -> Dict[str, Any]:
        """
        Retrieves the overall NOC status including control plane health score
        and heartbeat age.
        """
        status = {
            "control_plane_health_score": None,
            "heartbeat_age_seconds": None,
        }
        
        try:
            # Get heartbeat age
            age = await async_get_heartbeat_age_seconds(self.redis)
            status["heartbeat_age_seconds"] = age
            
            # Get health score
            scorer = OperationalHealthScorer(redis_client=self.redis)
            health = await scorer.get_score()
            status["control_plane_health_score"] = health.get("total_score")
            status["health_details"] = health
        except Exception as e:
            logger.warning("Failed to fetch NOC status details: %s", e)
            
        return status

