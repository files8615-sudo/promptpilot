import pytest
from services.chaos.chaos_runner import ChaosRunner

@pytest.mark.asyncio
async def test_chaos_runner_executes_drills():
    runner = ChaosRunner()
    
    # We just want to ensure it doesn't crash and completes the state machine
    await runner.run_drill("provider_outage")
    assert runner.active_drill is None
