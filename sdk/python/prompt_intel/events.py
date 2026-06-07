from typing import Any, Dict
from datetime import datetime
from pydantic import BaseModel, Field
import uuid

class BaseEvent(BaseModel):
    """Event Abstraction Layer Contract."""
    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    event_type: str
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    org_id: str
    tenant_id: str
    payload: Dict[str, Any]

class EventPublisher:
    """Standardized Event Publisher."""
    def __init__(self, backend_url: str):
        self.backend_url = backend_url
    
    async def publish(self, event: BaseEvent):
        """
        Publishes the event to the unified event bus.
        Implementation details abstracted from the user.
        """
        pass
