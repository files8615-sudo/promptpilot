import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from routers.command_center import router

app = FastAPI()
app.include_router(router, prefix="/api/command-center")
app.include_router(router, prefix="/ws/command-center")

client = TestClient(app)

def test_get_workflows():
    response = client.get("/api/command-center/workflows")
    assert response.status_code == 200
    data = response.json()
    assert "workflows" in data
    assert len(data["workflows"]) > 0
    assert data["workflows"][0]["id"] == "wf-alpha-092"

def test_get_escalations():
    response = client.get("/api/command-center/escalations")
    assert response.status_code == 200
    data = response.json()
    assert "escalations" in data
    assert len(data["escalations"]) > 0
    assert data["escalations"][0]["id"] == "ESC-8921"

def test_approve_escalation():
    # Attempt to approve ESC-8921
    response = client.post("/api/command-center/escalations/ESC-8921/approve")
    assert response.status_code == 200
    assert response.json() == {"status": "approved", "escalation_id": "ESC-8921"}
    
    # Try getting it again, it shouldn't be there
    response2 = client.get("/api/command-center/escalations")
    escalations = response2.json()["escalations"]
    assert not any(e["id"] == "ESC-8921" for e in escalations)

def test_reject_escalation():
    # Attempt to reject ESC-8922
    response = client.post("/api/command-center/escalations/ESC-8922/reject")
    assert response.status_code == 200
    assert response.json() == {"status": "rejected", "escalation_id": "ESC-8922"}
    
    # Try rejecting it again, should 404
    response2 = client.post("/api/command-center/escalations/ESC-8922/reject")
    assert response2.status_code == 404

def test_telemetry_websocket():
    with client.websocket_connect("/ws/command-center/telemetry") as websocket:
        data = websocket.receive_json()
        assert "p99_latency_ms" in data
        assert "active_workers" in data
        assert "token_velocity" in data
        assert "error_rate" in data
        assert "regional_volume" in data
        assert "latency_dist" in data
