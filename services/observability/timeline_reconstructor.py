import json
import logging
from typing import Any, Dict
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from redis.asyncio import Redis

logger = logging.getLogger(__name__)

class TimelineReconstructor:
    """
    Reconstructs the Unified Runtime Timeline for an AI request,
    pulling data from both Redis (ephemeral) and Postgres (persistent).
    """

    def __init__(self, db_session: AsyncSession, redis_client: Redis):
        self.db = db_session
        self.redis = redis_client

    async def _fetch_postgres_data(self, request_id: str) -> Dict[str, Any]:
        """
        Fetch all related relational data for the request timeline from Postgres.
        """
        data: Dict[str, Any] = {
            "routing": None,
            "escalation": None,
            "billing": None
        }
        
        try:
            # 1. Fetch routing decisions
            routing_query = text(
                "SELECT * FROM routing_decisions WHERE request_id = :request_id LIMIT 1"
            )
            routing_result = await self.db.execute(routing_query, {"request_id": request_id})
            routing_row = routing_result.mappings().first()
            if routing_row:
                data["routing"] = dict(routing_row)

            # 2. Fetch escalation traces
            escalation_query = text(
                "SELECT * FROM escalation_traces WHERE request_id = :request_id ORDER BY created_at ASC"
            )
            escalation_result = await self.db.execute(escalation_query, {"request_id": request_id})
            escalation_rows = escalation_result.mappings().all()
            if escalation_rows:
                data["escalation"] = [dict(row) for row in escalation_rows]

            # 3. Fetch billing/spend tracking
            billing_query = text(
                "SELECT * FROM org_spend_tracking WHERE request_id = :request_id LIMIT 1"
            )
            billing_result = await self.db.execute(billing_query, {"request_id": request_id})
            billing_row = billing_result.mappings().first()
            if billing_row:
                data["billing"] = dict(billing_row)
                
        except Exception as e:
            logger.error("Error fetching timeline data from Postgres for request %s: %s", request_id, e, exc_info=True)
            
        return data

    async def _fetch_redis_data(self, request_id: str) -> Dict[str, Any]:
        """
        Fetch ephemeral events and cache hits from Redis.
        """
        data: Dict[str, Any] = {
            "cache_events": [],
            "ingress_egress_events": []
        }
        
        try:
            cache_key = f"request:{request_id}:cache_events"
            events_key = f"request:{request_id}:events"
            
            cache_events_raw = await self.redis.lrange(cache_key, 0, -1)
            events_raw = await self.redis.lrange(events_key, 0, -1)
            
            data["cache_events"] = [json.loads(event) for event in cache_events_raw]
            data["ingress_egress_events"] = [json.loads(event) for event in events_raw]
            
        except Exception as e:
            logger.error("Error fetching timeline data from Redis for request %s: %s", request_id, e, exc_info=True)
            
        return data

    async def reconstruct_timeline(self, request_id: str) -> Dict[str, Any]:
        """
        Reconstructs the full timeline of a request across the AI platform.
        Returns a structured TimelineTree dictionary (Ingress -> Routing -> Cache -> Escalation -> Billing -> Egress).
        """
        db_data = await self._fetch_postgres_data(request_id)
        redis_data = await self._fetch_redis_data(request_id)
        
        # Parse ingress and egress from generic events
        events = redis_data.get("ingress_egress_events", [])
        ingress_event = next((event for event in events if event.get("type") == "ingress"), None)
        egress_event = next((event for event in events if event.get("type") == "egress"), None)

        timeline_tree = {
            "request_id": request_id,
            "timeline": {
                "ingress": ingress_event or {"status": "unknown", "message": "Ingress event missing or expired"},
                "routing": db_data.get("routing") or {"status": "unknown", "message": "Routing data missing"},
                "cache": redis_data.get("cache_events") or [],
                "escalation": db_data.get("escalation") or [],
                "billing": db_data.get("billing") or {"status": "unknown", "message": "Billing data missing"},
                "egress": egress_event or {"status": "unknown", "message": "Egress event missing or expired"}
            }
        }

        return timeline_tree
