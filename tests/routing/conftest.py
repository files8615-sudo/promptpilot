"""Pytest conftest for routing tests — resets singletons between tests."""
import pytest


@pytest.fixture(autouse=True)
def reset_routing_singletons():
    """Reset all module-level singletons before each test for isolation."""
    import services.routing.provider_registry as pr
    import services.routing.dynamic_weighter as dw
    import services.routing.cost_predictor as cp
    import services.routing.fallback_orchestrator as fo
    import services.routing.engine as eng

    pr._registry = None
    dw._weighter = None
    cp._predictor = None
    fo._orchestrator = None
    eng._engine = None

    yield

    # Reset again after test
    pr._registry = None
    dw._weighter = None
    cp._predictor = None
    fo._orchestrator = None
    eng._engine = None
