from typing import Optional, Dict, Any
from pydantic import BaseModel, Field

class SwarmEventPayload(BaseModel):
    schema_version: str = Field(default="v1", description="Schema governance version")
    event_type: str = Field(..., description="Type of event, e.g., 'swarm.node.completed'")
    correlation_id: str = Field(..., description="Global trace correlation ID")
    execution_id: str = Field(..., description="Unique execution instance ID")
    tenant_id: str = Field(..., description="Tenant owning this execution")
    provenance_id: Optional[str] = Field(None, description="Hash for audit trails")
    
    node_id: Optional[str] = None
    status: str = Field(..., description="Status (pending, running, completed, failed, stream_closed)")
    message: Optional[str] = None
    
    explainability: Optional[Dict[str, Any]] = Field(
        default=None, 
        description="Live intelligence overlay (e.g., routing_confidence, escalation_reason)"
    )
