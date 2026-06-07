from pydantic import BaseModel, Field
import uuid
import datetime
from typing import Dict, Any

class BaseInternalEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: str = Field(default_factory=lambda: datetime.datetime.now(datetime.UTC).isoformat())
    event_type: str
    tenant_id: str
    
class RoutingEvent(BaseInternalEvent):
    event_type: str = "routing_completed"
    provider_id: str
    model_id: str
    latency_ms: int
    cache_hit: bool

class EscalationEvent(BaseInternalEvent):
    event_type: str = "provider_escalation"
    original_provider: str
    fallback_provider: str
    reason: str
    
class BillingEvent(BaseInternalEvent):
    event_type: str = "cost_incurred"
    org_id: str
    cost_usd: float
    tokens: int
