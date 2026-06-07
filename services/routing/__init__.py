"""
services/routing — AI Routing Economics Engine v2

Public API:
  from services.routing import get_routing_engine, RoutingRequest

Quick start:
  engine   = get_routing_engine()
  decision = engine.decide(RoutingRequest(
      request_id="req_001", user_id="u_123", org_id=None,
      plan_code="pro", raw_input="Explain async/await in Python",
      mode="auto", wallet_balance=Decimal("500"),
      monthly_spend_usd=1.20, monthly_revenue_usd=4.20,
      ltv_score=0.65, retention_prob=0.80, risk_score=0.10,
      cache_probability=0.05,
  ))
  print(decision.provider, decision.model, decision.tier)
  # → groq  llama-3.3-70b-versatile  mid

  # Execute with fallback:
  report, result = await engine.execute_with_fallback(
      decision, my_llm_executor, {"messages": [...]}
  )
"""
from services.routing.engine import (
    AIRoutingEconomicsEngine,
    RoutingRequest,
    RoutingDecisionV2,
    get_routing_engine,
)
from services.routing.provider_registry import (
    ProviderRegistry,
    ProviderSpec,
    ModelPricing,
    LatencyProfile,
    ReliabilityMetrics,
    CostSnapshot,
    CircuitState,
    Region,
    get_registry,
)
from services.routing.dynamic_weighter import (
    DynamicWeighter,
    WeightedProvider,
    WeightConfig,
    get_weighter,
)
from services.routing.cost_predictor import (
    CostPredictor,
    CostEstimate,
    ActualCost,
    ProfitabilityReport,
    CacheAmplificationStats,
    get_cost_predictor,
)
from services.routing.fallback_orchestrator import (
    FallbackOrchestrator,
    FallbackReport,
    FallbackCandidate,
    get_fallback_orchestrator,
)
from services.routing.benchmarker import (
    ProviderBenchmarker,
    ProviderBenchmark,
    get_benchmarker,
)

__all__ = [
    # Engine
    "AIRoutingEconomicsEngine", "RoutingRequest", "RoutingDecisionV2", "get_routing_engine",
    # Registry
    "ProviderRegistry", "ProviderSpec", "ModelPricing", "LatencyProfile",
    "ReliabilityMetrics", "CostSnapshot", "CircuitState", "Region", "get_registry",
    # Weighter
    "DynamicWeighter", "WeightedProvider", "WeightConfig", "get_weighter",
    # Cost predictor
    "CostPredictor", "CostEstimate", "ActualCost", "ProfitabilityReport",
    "CacheAmplificationStats", "get_cost_predictor",
    # Fallback
    "FallbackOrchestrator", "FallbackReport", "FallbackCandidate", "get_fallback_orchestrator",
    # Benchmarker
    "ProviderBenchmarker", "ProviderBenchmark", "get_benchmarker",
]
