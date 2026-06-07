"""
Routing Engine FastAPI Router
Exposes HTTP endpoints for:
  - POST /route        – get a routing decision
  - GET  /status       – system-wide status
  - GET  /providers    – provider registry
  - GET  /telemetry    – routing metrics
  - GET  /circuit-breakers – circuit breaker status
  - POST /circuit-breakers/{provider_id}/reset
  - GET  /budget/{entity_id} – budget status
  - GET  /cache/stats  – cache stats
  - DELETE /cache      – flush cache
  - GET  /fallback-chains – configured chains
"""
from __future__ import annotations
import time
import logging
from typing import Optional, List
from fastapi import APIRouter, HTTPException, Query, Path, Depends
from pydantic import BaseModel, Field

from .engine import routing_engine, RoutingStrategy, RoutingRequest as _RoutingRequest
from .providers import Capability, ProviderTier, list_providers, PROVIDER_REGISTRY
from .circuit_breaker import circuit_registry
from .token_budget import token_budget_manager
from .inference_cache import inference_cache
from .telemetry import routing_telemetry

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/routing", tags=["Routing Engine"])


# ── Pydantic models ──────────────────────────────────────────────────────────

class MessageSchema(BaseModel):
    role: str = "user"
    content: str


class RouteRequestSchema(BaseModel):
    messages: List[MessageSchema]
    model_hint: Optional[str] = None
    required_capabilities: List[str] = Field(default_factory=list)
    preferred_tier: Optional[str] = None
    strategy: str = "hybrid"
    max_cost_usd: Optional[float] = None
    max_latency_ms: Optional[float] = None
    user_id: str = "anonymous"
    org_id: str = "default_org"
    temperature: float = 0.0
    max_tokens: int = 1024
    system_prompt: str = ""
    stream: bool = False
    estimated_input_tokens: int = 0
    estimated_output_tokens: int = 0


class RouteResponseSchema(BaseModel):
    request_id: str
    selected_provider: Optional[str]
    selected_provider_name: Optional[str]
    fallback_chain: List[str]
    strategy_used: str
    from_cache: bool
    estimated_cost_usd: float
    routing_latency_ms: float
    budget_warning: bool
    candidates_evaluated: List[str]
    provider_details: Optional[dict] = None


# ── Helpers ──────────────────────────────────────────────────────────────────

def _parse_capability(cap_str: str) -> Optional[Capability]:
    try:
        return Capability(cap_str)
    except ValueError:
        return None


def _parse_tier(tier_str: str) -> Optional[ProviderTier]:
    try:
        return ProviderTier(tier_str)
    except ValueError:
        return None


def _parse_strategy(strategy_str: str) -> RoutingStrategy:
    mapping = {
        "cost_optimized": RoutingStrategy.COST_OPTIMIZED,
        "latency_optimized": RoutingStrategy.LATENCY_OPTIMIZED,
        "quality_optimized": RoutingStrategy.QUALITY_OPTIMIZED,
        "health_weighted": RoutingStrategy.HEALTH_WEIGHTED,
        "round_robin": RoutingStrategy.ROUND_ROBIN,
        "failover": RoutingStrategy.FAILOVER,
        "hybrid": RoutingStrategy.HYBRID,
    }
    return mapping.get(strategy_str.lower(), RoutingStrategy.HYBRID)


# ── Routes ───────────────────────────────────────────────────────────────────

@router.post("/route", response_model=RouteResponseSchema, summary="Get routing decision")
async def route_request(body: RouteRequestSchema):
    """
    Compute an optimal routing decision for an LLM request.
    Returns selected provider, fallback chain, and cost estimate.
    Does NOT make the actual LLM call.
    """
    caps = [c for c in (_parse_capability(s) for s in body.required_capabilities) if c]
    tier = _parse_tier(body.preferred_tier) if body.preferred_tier else None
    strategy = _parse_strategy(body.strategy)

    req = _RoutingRequest(
        messages=[m.dict() for m in body.messages],
        model_hint=body.model_hint,
        required_capabilities=caps,
        preferred_tier=tier,
        strategy=strategy,
        max_cost_usd=body.max_cost_usd,
        max_latency_ms=body.max_latency_ms,
        user_id=body.user_id,
        org_id=body.org_id,
        temperature=body.temperature,
        max_tokens=body.max_tokens,
        system_prompt=body.system_prompt,
        stream=body.stream,
        estimated_input_tokens=body.estimated_input_tokens,
        estimated_output_tokens=body.estimated_output_tokens,
    )

    try:
        result = routing_engine.route(req)
    except Exception as e:
        raise HTTPException(status_code=503, detail=str(e))

    provider_details = None
    if result.selected_provider:
        p = result.selected_provider
        provider_details = {
            "id": p.id,
            "tier": p.tier.value,
            "region": p.region,
            "health_score": p.health.score,
            "health_status": p.health.status.value,
            "p50_latency_ms": p.sla.p50_latency_ms,
            "input_cost_per_mtok": p.cost_model.input_cost_per_mtok,
            "output_cost_per_mtok": p.cost_model.output_cost_per_mtok,
        }

    return RouteResponseSchema(
        request_id=result.request_id,
        selected_provider=result.selected_provider.id if result.selected_provider else None,
        selected_provider_name=result.selected_provider.name if result.selected_provider else None,
        fallback_chain=[p.id for p in result.fallback_chain],
        strategy_used=result.strategy_used.value,
        from_cache=result.from_cache,
        estimated_cost_usd=result.estimated_cost_usd,
        routing_latency_ms=result.routing_latency_ms,
        budget_warning=result.budget_warning,
        candidates_evaluated=result.candidates_evaluated,
        provider_details=provider_details,
    )


@router.get("/status", summary="System-wide routing status")
async def get_status():
    """Full system status: telemetry, cache, circuit breakers, provider health"""
    return routing_engine.system_status()


@router.get("/providers", summary="List provider registry")
async def list_all_providers(
    capability: Optional[str] = Query(None),
    tier: Optional[str] = Query(None),
    enabled_only: bool = Query(True),
):
    cap = _parse_capability(capability) if capability else None
    tier_enum = _parse_tier(tier) if tier else None
    providers = list_providers(capability=cap, tier=tier_enum, enabled_only=enabled_only)

    return [
        {
            "id": p.id,
            "name": p.name,
            "tier": p.tier.value,
            "region": p.region,
            "enabled": p.enabled,
            "weight": p.weight,
            "capabilities": [c.value for c in p.capabilities],
            "cost_model": {
                "input_cost_per_mtok": p.cost_model.input_cost_per_mtok,
                "output_cost_per_mtok": p.cost_model.output_cost_per_mtok,
            },
            "sla": {
                "p50_latency_ms": p.sla.p50_latency_ms,
                "p99_latency_ms": p.sla.p99_latency_ms,
                "availability": p.sla.availability,
                "rate_limit_rpm": p.sla.rate_limit_rpm,
                "max_context_tokens": p.sla.max_context_tokens,
            },
            "health": {
                "status": p.health.status.value,
                "score": round(p.health.score, 2),
                "success_rate": round(p.health.success_rate, 4),
                "avg_latency_ms": round(p.health.avg_latency_ms, 2),
                "circuit_state": circuit_registry.get(p.id).state.value,
            },
        }
        for p in providers
    ]


@router.get("/telemetry", summary="Routing telemetry and metrics")
async def get_telemetry(events: int = Query(50, le=1000)):
    return {
        "global": routing_telemetry.global_stats(),
        "providers": routing_telemetry.provider_stats(),
        "recent_events": routing_telemetry.recent_events(n=events),
    }


@router.get("/circuit-breakers", summary="Circuit breaker status")
async def get_circuit_breakers():
    return circuit_registry.all_statuses()


@router.post("/circuit-breakers/{provider_id}/reset", summary="Reset circuit breaker")
async def reset_circuit_breaker(provider_id: str = Path(...)):
    if provider_id not in PROVIDER_REGISTRY:
        raise HTTPException(status_code=404, detail=f"Provider '{provider_id}' not found")
    circuit_registry.get(provider_id).force_close()
    return {"provider_id": provider_id, "state": "closed", "message": "Circuit breaker reset"}


@router.post("/circuit-breakers/{provider_id}/trip", summary="Force-trip circuit breaker")
async def trip_circuit_breaker(provider_id: str = Path(...)):
    if provider_id not in PROVIDER_REGISTRY:
        raise HTTPException(status_code=404, detail=f"Provider '{provider_id}' not found")
    circuit_registry.get(provider_id).force_open()
    return {"provider_id": provider_id, "state": "open", "message": "Circuit breaker tripped"}


@router.get("/budget/{entity_id}", summary="Budget status for an entity")
async def get_budget_status(entity_id: str = Path(...)):
    return token_budget_manager.get_entity_status(entity_id)


@router.get("/budget", summary="Global budget overview")
async def get_global_budget():
    return token_budget_manager.global_snapshot()


@router.get("/cache/stats", summary="Inference cache statistics")
async def get_cache_stats():
    return inference_cache.stats()


@router.delete("/cache", summary="Flush inference cache")
async def flush_cache():
    inference_cache.flush()
    return {"message": "Cache flushed"}


@router.get("/cache/entries", summary="Cache entry list")
async def get_cache_entries():
    return inference_cache._l1.entries_info()


@router.get("/fallback-chains", summary="Configured fallback chains")
async def get_fallback_chains():
    result = {}
    for chain_name, provider_ids in routing_engine._fallback_configs.items():
        providers = []
        for pid in provider_ids:
            p = PROVIDER_REGISTRY.get(pid)
            if p:
                providers.append({
                    "id": p.id,
                    "name": p.name,
                    "tier": p.tier.value,
                    "health_score": p.health.score,
                    "circuit_state": circuit_registry.get(p.id).state.value,
                })
        result[chain_name] = providers
    return result


@router.get("/strategies", summary="Available routing strategies")
async def list_strategies():
    return [
        {"id": s.value, "name": s.value.replace("_", " ").title()}
        for s in RoutingStrategy
    ]


@router.get("/alerts", summary="Recent budget and health alerts")
async def get_alerts():
    return {
        "budget_alerts": token_budget_manager.recent_alerts(20),
    }
