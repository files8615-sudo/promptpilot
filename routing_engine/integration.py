"""
Integration shim: mount routing_engine into your existing FastAPI app.

Usage in main.py / api.py:
    from routing_engine.integration import mount_routing_engine
    mount_routing_engine(app)

Or manually:
    from routing_engine import routing_router
    app.include_router(routing_router)
"""
from __future__ import annotations
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import FastAPI

logger = logging.getLogger(__name__)


def mount_routing_engine(app: "FastAPI", prefix: str = "") -> None:
    """
    Mount the routing engine router onto an existing FastAPI application.
    Call this after creating the app but before any requests are handled.

    Args:
        app:    The FastAPI application instance
        prefix: Optional extra path prefix (default: "")
    """
    from routing_engine.router import router as routing_router
    app.include_router(routing_router, prefix=prefix)

    @app.get(f"{prefix}/routing/health", tags=["Routing Engine"], summary="Quick health check")
    async def routing_health():
        from routing_engine import routing_engine, circuit_registry, inference_cache
        healthy_count = sum(
            1 for s in circuit_registry.all_statuses()
            if s["state"] == "closed"
        )
        return {
            "status": "healthy",
            "version": "1.0.0",
            "providers_healthy": healthy_count,
            "cache_hit_rate": inference_cache._l1.hit_rate,
        }

    logger.info("Routing engine mounted at %s/routing", prefix)


def get_integration_snippet() -> str:
    """Returns Python snippet to add to main.py"""
    return '''
# ── Routing Engine Integration ─────────────────────────────────────────────
# Add this to your existing main.py / api.py after creating the FastAPI app:

from routing_engine.integration import mount_routing_engine
mount_routing_engine(app)

# Then access the routing engine directly:
from routing_engine import routing_engine, RoutingRequest, RoutingStrategy

async def my_llm_handler(prompt: str, user_id: str) -> str:
    req = RoutingRequest(
        messages=[{"role": "user", "content": prompt}],
        user_id=user_id,
        strategy=RoutingStrategy.HYBRID,
        required_capabilities=["chat", "text_generation"],
        temperature=0.0,     # enables caching
        max_tokens=512,
    )
    result = routing_engine.route(req)

    if result.from_cache:
        return result.cached_response["content"]

    if not result.selected_provider:
        raise Exception("No eligible provider")

    # Make the actual LLM call here using result.selected_provider
    # e.g., call your existing llm_service.py with result.selected_provider.id

    # After the call, record the outcome:
    routing_engine.record_outcome(
        result=result, request=req,
        success=True, actual_latency_ms=850,
        input_tokens=100, output_tokens=200,
        cost_usd=0.0042,
        response={"content": "...llm response..."},
    )
    return "...llm response..."
# ──────────────────────────────────────────────────────────────────────────
'''
