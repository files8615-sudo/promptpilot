"""
Event schemas for the AI Runtime Governance Platform streaming fabric.
All events published to NATS JetStream subjects are typed using these Pydantic models.
"""
import time
import uuid
from typing import Any, Dict, List, Optional

try:
    from pydantic import BaseModel, Field

    class BaseEvent(BaseModel):
        event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
        timestamp: float = Field(default_factory=time.time)
        trace_id: Optional[str] = None
        region: str = "us-east-1"

    class WorkflowStateEvent(BaseEvent):
        """Emitted on every DAG node state transition."""
        subject: str = "workflow.state"
        workflow_id: str
        node_id: str
        status: str   # 'pending' | 'running' | 'completed' | 'failed' | 'rolled_back' | 'escalated'
        payload: Optional[Dict[str, Any]] = None
        duration_ms: Optional[float] = None
        error: Optional[str] = None

    class PolicyEvaluationEvent(BaseEvent):
        """Emitted after every policy evaluation."""
        subject: str = "policy.evaluation"
        policy_id: str
        version: str
        outcome: bool   # True = allowed, False = denied
        duration_ms: float
        tenant_id: Optional[str] = None
        reasons: List[str] = Field(default_factory=list)

    class EscalationEvent(BaseEvent):
        """Emitted when human escalation is required."""
        subject: str = "workflow.escalation"
        escalation_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
        workflow_id: str
        node_id: Optional[str] = None
        reasons: List[str]
        risk_level: str = "high"   # 'low' | 'medium' | 'high' | 'critical'
        status: str = "pending"    # 'pending' | 'approved' | 'rejected'

    class TelemetrySnapshotEvent(BaseEvent):
        """Real-time telemetry snapshot published every 2 seconds."""
        subject: str = "telemetry.snapshots"
        p99_latency_ms: float
        p50_latency_ms: float
        tps: float                 # Transactions per second
        error_rate: float          # 0.0 - 1.0
        active_workers: int
        active_workflows: int
        queue_depth: int
        cache_hit_rate: float
        memory_mb: float
        cpu_percent: float

except ImportError:
    # Fallback dataclasses if pydantic is unavailable
    from dataclasses import dataclass, field as dc_field

    @dataclass
    class BaseEvent:
        event_id: str = dc_field(default_factory=lambda: str(uuid.uuid4()))
        timestamp: float = dc_field(default_factory=time.time)
        trace_id: Optional[str] = None
        region: str = "us-east-1"

    @dataclass
    class WorkflowStateEvent(BaseEvent):
        subject: str = "workflow.state"
        workflow_id: str = ""
        node_id: str = ""
        status: str = "pending"
        payload: Optional[Dict[str, Any]] = None
        duration_ms: Optional[float] = None
        error: Optional[str] = None

    @dataclass
    class TelemetrySnapshotEvent(BaseEvent):
        subject: str = "telemetry.snapshots"
        p99_latency_ms: float = 0.0
        p50_latency_ms: float = 0.0
        tps: float = 0.0
        error_rate: float = 0.0
        active_workers: int = 0
        active_workflows: int = 0
        queue_depth: int = 0
        cache_hit_rate: float = 0.0
        memory_mb: float = 0.0
        cpu_percent: float = 0.0
