import pytest
from services.deploy.release_guard import ReleaseGuard

@pytest.mark.asyncio
async def test_release_guard_blocks_on_freeze():
    guard = ReleaseGuard()
    guard.deployment_frozen = True
    
    passed = await guard.pre_flight_check("v1.5.0")
    assert passed is False
    
@pytest.mark.asyncio
async def test_release_guard_passes_if_all_clear():
    guard = ReleaseGuard()
    # Assuming default mocks return True
    passed = await guard.pre_flight_check("v1.5.0")
    assert passed is True
