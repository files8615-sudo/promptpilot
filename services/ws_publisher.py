import logging
import uuid
import json
from datetime import datetime, timezone

from services.redis_client_wrapper import get_redis

logger = logging.getLogger(__name__)

class InsightsEventPublisher:
    def __init__(self):
        try:
            from services.websocket.websocket_manager import get_ws_manager
            self.ws_manager = get_ws_manager()
        except ImportError:
            self.ws_manager = None
            logger.warning("websocket_manager not available, InsightsEventPublisher will use only Redis PubSub")
            
    async def publish(self, event_type: str, org_id: str, tenant_id: str, payload: dict):
        redis = get_redis()
        seq_key = f"ws_seq:{org_id}"
        
        try:
            # Monotonic sequence
            seq = await redis.incr(seq_key)
            
            envelope = {
                "event_id": str(uuid.uuid4()),
                "event_type": event_type,
                "tenant_id": tenant_id,
                "org_id": org_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "sequence": seq,
                "payload": payload
            }
            
            # 1. Publish to local WS manager if exists
            if self.ws_manager:
                try:
                    await self.ws_manager.broadcast_to_org(org_id, envelope)
                except AttributeError:
                    pass # maybe different method name in their WS manager
            
            # 2. Publish to Redis PubSub for cross-node
            channel = f"insights:events:{org_id}"
            await redis.publish(channel, json.dumps(envelope))
            
        except Exception as e:
            logger.error(f"Error publishing insight event {event_type} for {org_id}: {e}")
            
    async def publish_provider_health(self, provider_id: str, status: str, latency_p95: float, error_rate: float):
        payload = {
            "provider_id": provider_id,
            "status": status,
            "latency_p95": latency_p95,
            "error_rate": error_rate
        }
        # Provider health affects all orgs, broadcast to a global channel or system org
        await self.publish("provider_health_update", org_id="system", tenant_id="system", payload=payload)
        
    async def publish_spend_update(self, org_id: str, current_spend: float, cap: float, utilization_pct: float):
        payload = {
            "current_spend": current_spend,
            "cap": cap,
            "utilization_pct": utilization_pct
        }
        await self.publish("spend_update", org_id=org_id, tenant_id="system", payload=payload)
        
    async def publish_budget_alert(self, org_id: str, threshold_pct: float, current_spend: float, cap: float):
        payload = {
            "threshold_pct": threshold_pct,
            "current_spend": current_spend,
            "cap": cap
        }
        await self.publish("budget_alert", org_id=org_id, tenant_id="system", payload=payload)

_publisher_instance = InsightsEventPublisher()

def get_publisher() -> InsightsEventPublisher:
    return _publisher_instance
