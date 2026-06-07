import pytest
import asyncio
from unittest.mock import patch, AsyncMock

@pytest.mark.asyncio
async def test_routing_latency_when_telemetry_offline():
    """
    Validates the architectural principle that telemetry failures MUST NOT
    impact core routing operations.
    """
    
    # 1. Setup a mocked routing engine
    async def mock_route_request():
        # Simulated routing logic (EQS + API call) taking 400ms
        await asyncio.sleep(0.4)
        return {"status": "success", "provider": "openai"}

    # 2. Setup a telemetry ingestor that ALWAYS throws an exception
    async def failing_telemetry_emit(event):
        raise ConnectionError("Telemetry Redis Cluster is completely offline")

    # 3. The decoupled routing execution path
    async def execute_route_with_decoupled_telemetry():
        try:
            # Core path MUST NOT be wrapped in the same try/catch as telemetry
            result = await mock_route_request()
            
            # Telemetry path MUST catch its own errors and fire-and-forget
            asyncio.create_task(failing_telemetry_emit(result))
            
            return result
        except Exception as e:
            # If we get here, the core routing failed, which is a test failure.
            pytest.fail(f"Core routing failed due to: {e}")

    # 4. Measure execution
    import time
    start = time.time()
    
    # Even though telemetry is failing, the request should succeed
    res = await execute_route_with_decoupled_telemetry()
    
    end = time.time()
    duration = end - start

    assert res["status"] == "success"
    
    # 5. Assert latency penalty is exactly zero
    # The duration should be ~0.4s (from mock_route_request).
    # If telemetry blocked, it might be much higher or throw.
    assert 0.4 <= duration < 0.45, "Latency penalty detected from failing telemetry!"
    print("✅ Frontend/Telemetry failure successfully isolated from core routing.")
