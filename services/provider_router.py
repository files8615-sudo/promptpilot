import asyncio
import logging
import time
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field

from shared_state import get_cache_redis_client, redis_call
from observability.instruments import record_routing_decision
from observability.sdk import get_tracer
from services.telemetry_lineage import record_execution_lineage

logger = logging.getLogger(__name__)

@dataclass
class ProviderStats:
    name: str
    success_count: int = 0
    error_count: int = 0
    timeout_count: int = 0
    total_latency_ms: float = 0.0
    latencies: List[float] = field(default_factory=list)
    
    @property
    def error_rate(self) -> float:
        total = self.success_count + self.error_count + self.timeout_count
        return self.error_count / total if total > 0 else 0.0

    @property
    def timeout_rate(self) -> float:
        total = self.success_count + self.error_count + self.timeout_count
        return self.timeout_count / total if total > 0 else 0.0
        
    @property
    def p50_latency(self) -> float:
        if not self.latencies: return 0.0
        return sorted(self.latencies)[int(len(self.latencies) * 0.5)]

    @property
    def p95_latency(self) -> float:
        if not self.latencies: return 0.0
        return sorted(self.latencies)[int(len(self.latencies) * 0.95)]
        
    def record(self, latency_ms: float, error: bool = False, timeout: bool = False):
        if timeout:
            self.timeout_count += 1
        elif error:
            self.error_count += 1
        else:
            self.success_count += 1
            self.total_latency_ms += latency_ms
            self.latencies.append(latency_ms)
            if len(self.latencies) > 100:
                self.latencies.pop(0)


class ProviderRouter:
    """
    Multi-provider router with predictive failover, fallback chaining, and circuit breaking.
    """
    
    PROVIDERS = {
        "groq": {"models": ["llama-3.1-8b-instant", "llama-3.1-70b-versatile"], "base_cost": 0.0001, "capabilities": ["fast", "json", "reasoning"]},
        "openai": {"models": ["gpt-4o-mini", "gpt-4o"], "base_cost": 0.0005, "capabilities": ["reasoning", "code", "json"]},
        "anthropic": {"models": ["claude-3-5-haiku-20241022", "claude-3-5-sonnet-20241022"], "base_cost": 0.003, "capabilities": ["reasoning", "code"]},
    }

    def __init__(self):
        self.stats: Dict[str, ProviderStats] = {p: ProviderStats(p) for p in self.PROVIDERS}
        self.circuit_breakers: Dict[str, bool] = {p: False for p in self.PROVIDERS}
        self.circuit_cooldown_until: Dict[str, float] = {p: 0.0 for p in self.PROVIDERS}

    async def record_execution(self, provider: str, latency_ms: float, error: bool = False, timeout: bool = False):
        """Record telemetry for provider to maintain profiling windows."""
        if provider not in self.stats:
            self.stats[provider] = ProviderStats(provider)
        
        self.stats[provider].record(latency_ms, error, timeout)
        
        # Predictive degradation detection
        stats = self.stats[provider]
        if stats.error_rate > 0.2 or stats.timeout_rate > 0.1:
            logger.warning(f"[ProviderRouter] {provider} is degrading. Triggering circuit breaker.")
            self.circuit_breakers[provider] = True
            self.circuit_cooldown_until[provider] = time.time() + 60.0 # 60s cooldown

        try:
            record_routing_decision(provider, provider, "record_execution", fallback=error or timeout, margin_pct=0.0)
        except Exception:
            pass

    def get_healthy_providers(self) -> List[str]:
        healthy = []
        for p in self.PROVIDERS:
            # Check if circuit is open and cooldown expired
            if self.circuit_breakers[p]:
                if time.time() > self.circuit_cooldown_until[p]:
                    logger.info(f"[ProviderRouter] {provider} cooldown expired. Resetting circuit breaker.")
                    self.circuit_breakers[p] = False
                else:
                    continue
            healthy.append(p)
        return healthy

    def route(self, task_type: str, required_capability: str, budget_mode: str, tenant_override: Optional[str] = None) -> Tuple[str, str]:
        """
        Selects the best provider based on task capabilities, budget, and health.
        Returns (provider, model_name). Only considers providers whose API keys
        are actually configured in ModelGateway.
        """
        # --- Resolve which providers have valid API keys configured ---
        try:
            from services.model_gateway import get_model_gateway
            gw_status = get_model_gateway().get_provider_status()
            # ModelGateway uses 'claude' but ProviderRouter uses 'anthropic'
            _key_map = {"groq": "groq", "openai": "openai", "anthropic": "claude"}
            configured = {p for p in self.PROVIDERS if gw_status.get(_key_map.get(p, p), False)}
        except Exception:
            configured = set(self.PROVIDERS.keys())  # fallback: assume all configured

        if tenant_override and not self.circuit_breakers.get(tenant_override, False) and tenant_override in configured:
            return tenant_override, self.PROVIDERS[tenant_override]["models"][0]

        healthy = [p for p in self.get_healthy_providers() if p in configured]
        if not healthy:
            # No configured+healthy provider. Pick the first configured one as last resort.
            if configured:
                fallback = next(iter(configured))
                return fallback, self.PROVIDERS[fallback]["models"][0]
            return "groq", "llama-3.1-8b-instant"  # absolute last resort

        # Filter by capability
        capable = [p for p in healthy if required_capability in self.PROVIDERS[p]["capabilities"]]
        if not capable:
            capable = healthy

        # Sort by cost and latency
        if budget_mode == "COST_PRESSURE":
            capable.sort(key=lambda p: self.PROVIDERS[p]["base_cost"])
        else:
            capable.sort(key=lambda p: self.stats[p].p50_latency)

        selected = capable[0]
        # Map task to model
        model = self.PROVIDERS[selected]["models"][0]
        if task_type in ["reasoning", "complex"] and len(self.PROVIDERS[selected]["models"]) > 1:
            model = self.PROVIDERS[selected]["models"][1]

        try:
            tracer = get_tracer()
            with tracer.start_as_current_span("llm.routing.decision") as span:
                span.set_attribute("routing.task_type", task_type)
                span.set_attribute("routing.required_capability", required_capability)
                span.set_attribute("routing.budget_mode", budget_mode)
                span.set_attribute("routing.selected_provider", selected)
                span.set_attribute("routing.selected_model", model)
                span.set_attribute("routing.healthy_count", len(healthy))
                span.set_attribute("routing.capable_count", len(capable))
                record_routing_decision(selected, model, budget_mode, fallback=(selected != capable[0] if capable else False), margin_pct=0.0)
        except Exception:
            pass

        return selected, model

    def get_fallback_chain(self, primary: str) -> List[str]:
        """Returns ordered list of fallback providers if primary fails."""
        healthy = self.get_healthy_providers()
        fallbacks = [p for p in healthy if p != primary]
        # Default chain
        return fallbacks if fallbacks else [p for p in self.PROVIDERS if p != primary]

provider_router = ProviderRouter()
