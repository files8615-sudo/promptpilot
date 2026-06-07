import json
import logging
import asyncio
import uuid
from typing import Dict, Any, List
from fastapi import APIRouter, Request, BackgroundTasks, Header, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from services.auth_service import require_admin_role
from services.redis_client_wrapper import get_redis

from services.autonomous_loop import AutonomousControlLoop
from services.swarm_orchestrator import SwarmOrchestrator
from services.edge_provisioner import EdgeProvisioner

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/v3-autonomy",
    tags=["v3-autonomy"]
)

class SwarmExecuteRequest(BaseModel):
    workflow_definition: Dict[str, Any]
    initial_payload: Dict[str, Any]
    tenant_id: str = "default_tenant"
    correlation_id: str = "default_corr"

class AutonomousActionResponse(BaseModel):
    id: str
    timestamp: str
    target: str
    action: str
    reason: str
    status: str

MOCK_ACTIONS: List[AutonomousActionResponse] = [
    AutonomousActionResponse(
        id="act_001",
        timestamp="2024-05-29T10:15:30Z",
        target="router_llm_primary",
        action="update_routing_weight",
        reason="High latency detected on primary provider",
        status="completed"
    ),
    AutonomousActionResponse(
        id="act_002",
        timestamp="2024-05-29T11:42:15Z",
        target="tenant_459",
        action="update_budget",
        reason="Approaching hard cap at excessive velocity",
        status="completed"
    ),
    AutonomousActionResponse(
        id="act_003",
        timestamp="2024-05-29T14:05:00Z",
        target="db_cluster_read_replica",
        action="scale_capacity",
        reason="CPU utilization > 95% for 5 minutes",
        status="failed_fallback_triggered"
    )
]

@router.get("/autonomous-actions", response_model=List[AutonomousActionResponse])
async def get_autonomous_actions():
    """
    Returns a list of recent autonomous actions taken by the control loop.
    """
    return MOCK_ACTIONS

@router.post("/swarm/execute")
async def execute_swarm(request: Request, payload: SwarmExecuteRequest, background_tasks: BackgroundTasks):
    """
    Kicks off a swarm execution in the background and returns an execution ID.
    Decoupled from observability to ensure control plane safety.
    """
    orchestrator = SwarmOrchestrator()
    execution_id = f"exec_{uuid.uuid4().hex[:8]}"
    
    background_tasks.add_task(
        orchestrator.execute_workflow,
        workflow_definition=payload.workflow_definition,
        initial_payload=payload.initial_payload,
        execution_id=execution_id,
        tenant_id=payload.tenant_id,
        correlation_id=payload.correlation_id
    )
            
    return {"status": "queued", "execution_id": execution_id}

@router.get("/swarm/stream/{execution_id}")
async def swarm_stream(execution_id: str, request: Request, last_event_id: str = Header(None, alias="Last-Event-ID")):
    """
    Consumes a swarm execution stream from Redis, supporting Last-Event-ID replay.
    Includes heartbeat and strict backpressure disconnect checks.
    """
    redis = get_redis()
    
    async def event_generator():
        current_id = last_event_id or "0-0"
        try:
            while True:
                # Disconnect Check & Backpressure
                if await request.is_disconnected():
                    logger.warning(f"Client disconnected from stream {execution_id}")
                    break
                
                # Block for 2 seconds to get new events, allowing us to send a heartbeat
                messages = await redis.xread(
                    {f"swarm_events:{execution_id}": current_id},
                    count=10,
                    block=2000
                )
                
                if not messages:
                    # Heartbeat frame to prevent proxy/firewall timeouts
                    yield ": keepalive\n\n"
                    continue
                
                for stream_name, events in messages:
                    for event_id, event_data in events:
                        current_id = event_id
                        data_str = event_data.get(b"data", b"").decode("utf-8")
                        yield f"id: {event_id}\nevent: status_update\ndata: {data_str}\n\n"
                        
                        # Stop streaming if stream closed
                        if '"status":"stream_closed"' in data_str or '"status": "stream_closed"' in data_str:
                            return
                        
        except Exception as e:
            logger.exception("Autonomy stream error")
            yield f"event: error\ndata: {json.dumps({'error': 'stream_error', 'code': 'E_INTERNAL'})}\n\n"
            
    return StreamingResponse(event_generator(), media_type="text/event-stream")

@router.post("/trigger-anomaly", dependencies=[Depends(require_admin_role)])
async def trigger_anomaly(anomaly_data: Dict[str, Any], background_tasks: BackgroundTasks):
    """
    Evaluates an anomaly and conditionally triggers background mitigations.
    For testing the AutonomousControlLoop.
    """
    control_loop = AutonomousControlLoop()
    
    try:
        evaluation_result = await control_loop.evaluate_anomaly(anomaly_data)
        
        if evaluation_result.get("status") == "plan_generated":
            plan = evaluation_result["plan"]
            background_tasks.add_task(control_loop.execute_mitigation, plan)
            return {"message": "Anomaly recognized, mitigation plan queued.", "plan": plan}
            
        return {"message": "Anomaly evaluated. No action required.", "details": evaluation_result}
    finally:
        pass

class TriggerHealingRequest(BaseModel):
    region: str

@router.get("/federation-status")
async def get_federation_status(request: Request):
    """
    Returns federation nodes via an SSE stream instead of polling, powered by Redis Pub/Sub.
    """
    redis = get_redis()
    pubsub = redis.pubsub()
    await pubsub.subscribe("federation_updates")

    async def event_generator():
        try:
            # Send initial state immediately
            initial_state = {
                "nodes": [
                    {"region": "us-east", "health_status": "healthy", "active_modal_streams": ["text", "audio"], "local_trust_score": 0.98},
                    {"region": "eu-west", "health_status": "degraded", "active_modal_streams": ["text", "video"], "local_trust_score": 0.85},
                    {"region": "ap-south", "health_status": "healthy", "active_modal_streams": ["text"], "local_trust_score": 0.99}
                ]
            }
            yield f"event: status_update\ndata: {json.dumps(initial_state)}\n\n"
            
            while True:
                if await request.is_disconnected():
                    logger.warning("Client disconnected from federation stream")
                    break
                    
                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=2.0)
                if message and message['type'] == 'message':
                    data_str = message['data'].decode('utf-8')
                    yield f"event: status_update\ndata: {data_str}\n\n"
                else:
                    yield ": keepalive\n\n"
                    
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.exception("Federation stream error")
            yield f"event: error\ndata: {json.dumps({'error': 'stream_error', 'code': 'E_INTERNAL'})}\n\n"
        finally:
            await pubsub.unsubscribe("federation_updates")
            
    return StreamingResponse(event_generator(), media_type="text/event-stream")

@router.post("/trigger-healing")
async def trigger_healing(request_payload: TriggerHealingRequest, request: Request):
    """
    Accepts a region and invokes the EdgeProvisioner, streaming status updates back.
    """
    provisioner = EdgeProvisioner()
    
    async def event_generator():
        try:
            async for status_update in provisioner.provision_edge_node(region=request_payload.region, capacity_units=100):
                if await request.is_disconnected():
                    break
                data_str = json.dumps(status_update)
                yield f"event: status_update\ndata: {data_str}\n\n"
        except Exception as e:
            logger.exception("Edge provisioning stream error")
            yield f"event: error\ndata: {json.dumps({'error': 'stream_error', 'code': 'E_INTERNAL'})}\n\n"
        finally:
            yield f"event: done\ndata: {json.dumps({'status': 'stream_closed'})}\n\n"
            
    return StreamingResponse(event_generator(), media_type="text/event-stream")
