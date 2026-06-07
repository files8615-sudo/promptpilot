import asyncio
import random
from typing import List, Dict, Any
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, HTTPException

router = APIRouter()

# Global mock state for the Command Center UI
mock_workflows = [
    {"id": "wf-alpha-092", "status": "running", "nodes": [
        {"id": "A", "label": "Agent_Extraction", "x": 100, "y": 150, "status": "completed"},
        {"id": "B", "label": "Agent_Analysis", "x": 300, "y": 80, "status": "completed"},
        {"id": "C", "label": "Agent_Translation", "x": 300, "y": 220, "status": "active"},
        {"id": "D", "label": "Agent_Aggregation", "x": 500, "y": 150, "status": "pending"},
    ], "edges": [
        {"source": "A", "target": "B"},
        {"source": "A", "target": "C"},
        {"source": "B", "target": "D"},
        {"source": "C", "target": "D"},
    ]}
]

mock_escalations = [
    {
        "id": "ESC-8921",
        "workflowId": "wf-financial-batch",
        "agent": "Agent_Funds_Transfer",
        "reason": "Requirement failed: user.clearance >= 3.0",
        "context": {"amount": 50000, "destination": "External Account"},
        "time": "2 mins ago",
        "risk": "high"
    },
    {
        "id": "ESC-8922",
        "workflowId": "wf-db-maintenance",
        "agent": "Agent_DB_Admin",
        "reason": "Policy AST Conflict: action='DROP_TABLE'",
        "context": {"target": "prod_users", "scope": "global"},
        "time": "15 mins ago",
        "risk": "critical"
    }
]

@router.get("/workflows")
async def get_workflows():
    return {"workflows": mock_workflows}

@router.get("/escalations")
async def get_escalations():
    return {"escalations": mock_escalations}

@router.post("/escalations/{escalation_id}/approve")
async def approve_escalation(escalation_id: str):
    global mock_escalations
    initial_length = len(mock_escalations)
    mock_escalations = [e for e in mock_escalations if e["id"] != escalation_id]
    if len(mock_escalations) == initial_length:
        raise HTTPException(status_code=404, detail="Escalation not found")
    return {"status": "approved", "escalation_id": escalation_id}

@router.post("/escalations/{escalation_id}/reject")
async def reject_escalation(escalation_id: str):
    global mock_escalations
    initial_length = len(mock_escalations)
    mock_escalations = [e for e in mock_escalations if e["id"] != escalation_id]
    if len(mock_escalations) == initial_length:
        raise HTTPException(status_code=404, detail="Escalation not found")
    return {"status": "rejected", "escalation_id": escalation_id}


@router.websocket("/telemetry")
async def telemetry_websocket(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            # Generate simulated telemetry data
            telemetry_data = {
                "p99_latency_ms": random.randint(200, 300),
                "active_workers": 1024 + random.randint(-10, 10),
                "token_velocity": 142 + random.uniform(-5, 5),
                "error_rate": round(random.uniform(0.005, 0.02), 3),
                "regional_volume": [random.randint(50, 100) for _ in range(20)],
                "latency_dist": [random.randint(30, 90) for _ in range(20)],
            }
            await websocket.send_json(telemetry_data)
            await asyncio.sleep(2)
    except WebSocketDisconnect:
        pass
