"""
Routing Engine — Public API exports
"""
from .providers import (
    Provider, ProviderTier, Capability, HealthStatus,
    CostModel, SLAProfile, ProviderHealth,
    list_providers, get_provider, PROVIDER_REGISTRY,
)
from .circuit_breaker import (
    CircuitBreaker, CircuitBreakerConfig, CircuitBreakerRegistry,
    CircuitBreakerOpenError, CircuitState, circuit_registry,
)
from .token_budget import (
    TokenBudgetManager, BudgetPolicy, BudgetLimit, BudgetPeriod,
    BudgetAction, BudgetExceededError, token_budget_manager,
)
from .inference_cache import InferenceCache, CacheEntry, inference_cache
from .telemetry import (
    RoutingTelemetry, RoutingEvent, RoutingOutcome,
    ProviderMetrics, LatencyHistogram, routing_telemetry, new_request_id,
)
from .engine import (
    RoutingEngine, RoutingStrategy, RoutingRequest, RoutingResult,
    ProviderSelector, ProviderHealthScorer, routing_engine,
)
from .router import router as routing_router

__all__ = [
    # Providers
    "Provider", "ProviderTier", "Capability", "HealthStatus",
    "CostModel", "SLAProfile", "ProviderHealth",
    "list_providers", "get_provider", "PROVIDER_REGISTRY",
    # Circuit Breakers
    "CircuitBreaker", "CircuitBreakerConfig", "CircuitBreakerRegistry",
    "CircuitBreakerOpenError", "CircuitState", "circuit_registry",
    # Token Budget
    "TokenBudgetManager", "BudgetPolicy", "BudgetLimit", "BudgetPeriod",
    "BudgetAction", "BudgetExceededError", "token_budget_manager",
    # Cache
    "InferenceCache", "CacheEntry", "inference_cache",
    # Telemetry
    "RoutingTelemetry", "RoutingEvent", "RoutingOutcome",
    "ProviderMetrics", "LatencyHistogram", "routing_telemetry", "new_request_id",
    # Engine
    "RoutingEngine", "RoutingStrategy", "RoutingRequest", "RoutingResult",
    "ProviderSelector", "ProviderHealthScorer", "routing_engine",
    # FastAPI
    "routing_router",
]

__version__ = "1.0.0"
