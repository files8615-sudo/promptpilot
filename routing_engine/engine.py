"""
Core Routing Engine
Implements all routing strategies:
  1. Capability-Aware Routing  – filter by what providers can do
  2. Cost-Aware Routing        – optimize for lowest cost
  3. Latency-Aware Selection   – optimize for lowest latency
  4. Health Score Routing      – weighted by provider health
  5. Failover Chains           – ordered fallback sequences
  6. Round-Robin / Weighted    – load balancing
  7. Priority Routing          – premium tier first

The engine orchestrates: cache → budget → circuit breaker → selector → fallback.
"""
from __future__ import annotations
import time
import asyncio
import threading
import logging
import random
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, List, Dict, Any, Callable, Awaitable

from .providers import Provider, Capability, ProviderTier, list_providers, get_provider
from .circuit_breaker import circuit_registry, CircuitBreakerOpenError, CircuitBreakerConfig
from .token_budget import token_budget_manager, BudgetAction, BudgetExceededError
from .inference_cache import inference_cache
from .telemetry import (
    routing_telemetry, RoutingEvent, RoutingOutcome, new_request_id
)

logger = logging.getLogger(__name__)


class RoutingStrategy(Enum):
    COST_OPTIMIZED = "cost_optimized"          # Lowest estimated cost
    LATENCY_OPTIMIZED = "latency_optimized"    # Lowest p50 latency
    QUALITY_OPTIMIZED = "quality_optimized"    # Premium tier priority
    HEALTH_WEIGHTED = "health_weighted"        # Weighted by health score
    ROUND_ROBIN = "round_robin"                # Weighted round-robin
    FAILOVER = "failover"                      # Strict ordered failover
    HYBRID = "hybrid"                          # Composite score (default)


@dataclass
class RoutingRequest:
    """Fully specified routing request"""
    messages: List[dict]
    model_hint: Optional[str] = None           # Preferred provider/model
    required_capabilities: List[Capability] = field(default_factory=list)
    preferred_tier: Optional[ProviderTier] = None
    strategy: RoutingStrategy = RoutingStrategy.HYBRID
    max_cost_usd: Optional[float] = None       # Per-request cost cap
    max_latency_ms: Optional[float] = None     # Latency SLA
    user_id: str = "anonymous"
    org_id: str = "default_org"
    temperature: float = 0.0
    max_tokens: int = 1024
    system_prompt: str = ""
    stream: bool = False
    metadata: dict = field(default_factory=dict)
    # Estimated sizes (filled in by engine)
    estimated_input_tokens: int = 0
    estimated_output_tokens: int = 0


@dataclass
class RoutingResult:
    """Result of a routing decision (before the actual LLM call)"""
    request_id: str
    selected_provider: Optional[Provider]
    fallback_chain: List[Provider]              # ordered alternatives
    strategy_used: RoutingStrategy
    score: float = 0.0
    from_cache: bool = False
    cached_response: Optional[dict] = None
    estimated_cost_usd: float = 0.0
    budget_warning: bool = False
    routing_latency_ms: float = 0.0
    candidates_evaluated: List[str] = field(default_factory=list)


# ── Provider Selector ────────────────────────────────────────────────────────

class ProviderSelector:
    """Scores and selects providers for a given request"""

    # Weights for HYBRID strategy composite score
    HYBRID_WEIGHTS = {
        "health": 0.35,
        "latency": 0.25,
        "cost": 0.25,
        "capability": 0.15,
    }

    def __init__(self):
        self._rr_index: Dict[str, int] = {}   # round-robin state per capability set
        self._rr_lock = threading.Lock()

    def filter_eligible(self, request: RoutingRequest) -> List[Provider]:
        """Filter providers that can handle the request"""
        providers = list_providers(enabled_only=True)

        # Capability filter
        for cap in request.required_capabilities:
            providers = [p for p in providers if p.supports(cap)]

        # Context window filter
        if request.estimated_input_tokens > 0:
            providers = [
                p for p in providers
                if p.can_handle(request.estimated_input_tokens, request.estimated_output_tokens)
            ]

        # Preferred tier filter
        if request.preferred_tier:
            tier_providers = [p for p in providers if p.tier == request.preferred_tier]
            if tier_providers:
                providers = tier_providers

        # Cost cap filter
        if request.max_cost_usd is not None:
            providers = [
                p for p in providers
                if p.estimate_cost(request.estimated_input_tokens, request.estimated_output_tokens)
                   <= request.max_cost_usd
            ]

        # Latency SLA filter
        if request.max_latency_ms is not None:
            providers = [p for p in providers if p.sla.p50_latency_ms <= request.max_latency_ms]

        # Circuit breaker filter – exclude OPEN circuits
        providers = [
            p for p in providers
            if circuit_registry.get(p.id).state.value != "open"
        ]

        return providers

    def score_provider(self, provider: Provider, request: RoutingRequest) -> float:
        """Compute a composite routing score (higher = better)"""
        if request.strategy == RoutingStrategy.COST_OPTIMIZED:
            cost = provider.estimate_cost(request.estimated_input_tokens, request.estimated_output_tokens)
            return 1.0 / max(cost, 0.0001)

        if request.strategy == RoutingStrategy.LATENCY_OPTIMIZED:
            return 1.0 / max(provider.sla.p50_latency_ms, 1)

        if request.strategy == RoutingStrategy.QUALITY_OPTIMIZED:
            tier_scores = {
                ProviderTier.PREMIUM: 1.0,
                ProviderTier.STANDARD: 0.7,
                ProviderTier.ECONOMY: 0.4,
                ProviderTier.EDGE: 0.5,
            }
            return tier_scores.get(provider.tier, 0.5) * provider.health.score / 100

        if request.strategy == RoutingStrategy.HEALTH_WEIGHTED:
            return provider.health.score / 100

        # HYBRID: composite score
        health_score = provider.health.score / 100  # 0-1

        max_latency = 5000
        latency_score = 1.0 - min(provider.sla.p50_latency_ms / max_latency, 1.0)

        cost = provider.estimate_cost(request.estimated_input_tokens, request.estimated_output_tokens)
        cost_score = 1.0 / (1.0 + cost * 100)  # higher cost → lower score

        cap_score = len(provider.capabilities) / 14  # normalize by max ~14 capabilities

        w = self.HYBRID_WEIGHTS
        return (
            w["health"] * health_score
            + w["latency"] * latency_score
            + w["cost"] * cost_score
            + w["capability"] * cap_score
        )

    def select(
        self, eligible: List[Provider], request: RoutingRequest
    ) -> tuple[Optional[Provider], List[Provider]]:
        """
        Returns (selected_provider, fallback_chain).
        fallback_chain is ordered list of alternatives.
        """
        if not eligible:
            return None, []

        if request.strategy == RoutingStrategy.ROUND_ROBIN:
            key = ",".join(sorted(p.id for p in eligible))
            with self._rr_lock:
                idx = self._rr_index.get(key, 0) % len(eligible)
                self._rr_index[key] = idx + 1
            selected = eligible[idx]
            fallback = [p for p in eligible if p.id != selected.id]
            return selected, fallback

        if request.strategy == RoutingStrategy.FAILOVER:
            # Sort by tier then health
            ordered = sorted(
                eligible,
                key=lambda p: (
                    -list(ProviderTier).index(p.tier),  # premium first
                    -p.health.score,
                ),
            )
            return ordered[0], ordered[1:]

        # Scored strategies: score all, pick best, rest = fallback
        scored = sorted(eligible, key=lambda p: self.score_provider(p, request), reverse=True)
        return scored[0], scored[1:]


# ── Health Scorer ────────────────────────────────────────────────────────────

class ProviderHealthScorer:
    """
    Periodically re-evaluates provider health scores by probing
    (via synthetic HEAD requests or lightweight ping calls).
    Runs as a background daemon thread.
    """

    def __init__(self, interval_s: float = 30.0):
        self.interval_s = interval_s
        self._running = False
        self._thread: Optional[threading.Thread] = None

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True, name="ProviderHealthScorer")
        self._thread.start()
        logger.info("ProviderHealthScorer started (interval=%.0fs)", self.interval_s)

    def stop(self):
        self._running = False

    def _run(self):
        while self._running:
            try:
                self._score_all_providers()
            except Exception as e:
                logger.error("HealthScorer error: %s", e)
            time.sleep(self.interval_s)

    def _score_all_providers(self):
        from .providers import PROVIDER_REGISTRY
        for provider in PROVIDER_REGISTRY.values():
            if not provider.enabled:
                continue
            cb = circuit_registry.get(provider.id)
            if cb.state.value == "open":
                provider.health.status = provider.health.status.__class__("unhealthy")
                provider.health.score = max(0.0, provider.health.score - 10)
            # In production: send a lightweight probe request here and
            # call provider.health.record_success/record_failure based on result


# ── Main Routing Engine ──────────────────────────────────────────────────────

class RoutingEngine:
    """
    Orchestrates the full routing decision pipeline:
    1. Cache lookup
    2. Token budget check
    3. Provider selection (capability + strategy scoring)
    4. Circuit breaker enforcement
    5. Fallback chain building
    """

    def __init__(self):
        self._selector = ProviderSelector()
        self._health_scorer = ProviderHealthScorer(interval_s=30)
        self._health_scorer.start()

        # Failover chain configurations per strategy
        self._fallback_configs: Dict[str, List[str]] = {
            "premium_chain": [
                "openai-gpt4o",
                "anthropic-claude-sonnet",
                "google-gemini-pro",
                "mistral-large",
                "openai-gpt4o-mini",
            ],
            "economy_chain": [
                "google-gemini-flash",
                "anthropic-claude-haiku",
                "mistral-nemo",
                "groq-llama-3",
            ],
            "speed_chain": [
                "groq-llama-3",
                "google-gemini-flash",
                "anthropic-claude-haiku",
                "openai-gpt4o-mini",
            ],
        }

        logger.info("RoutingEngine initialized")

    def estimate_tokens(self, request: RoutingRequest):
        """Estimate token counts from messages (rough heuristic)"""
        if request.estimated_input_tokens == 0:
            text = " ".join(
                m.get("content", "") for m in request.messages
                if isinstance(m.get("content"), str)
            ) + request.system_prompt
            # Rough approximation: 1 token ≈ 4 chars
            request.estimated_input_tokens = max(1, len(text) // 4)
        if request.estimated_output_tokens == 0:
            request.estimated_output_tokens = request.max_tokens

    def route(self, request: RoutingRequest) -> RoutingResult:
        """
        Synchronous routing decision.
        Returns a RoutingResult with selected provider and fallback chain.
        Does NOT make the actual LLM call – that is the caller's responsibility.
        """
        start_ts = time.time()
        request_id = new_request_id()
        self.estimate_tokens(request)

        # ── Step 1: Cache lookup ──────────────────────────────────────────
        if not request.stream and request.temperature <= 0.1:
            cache_key = inference_cache.build_cache_key(
                model=request.model_hint or "default",
                messages=request.messages,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                system=request.system_prompt,
            )
            cached = inference_cache.get(cache_key)
            if cached:
                routing_latency = (time.time() - start_ts) * 1000
                inference_cache.record_cache_hit_savings(
                    cached.input_tokens, cached.output_tokens, cached.cost_usd
                )
                routing_telemetry.record_event(RoutingEvent(
                    request_id=request_id,
                    ts=start_ts,
                    user_id=request.user_id,
                    org_id=request.org_id,
                    selected_provider=cached.provider_id,
                    candidate_providers=[],
                    routing_strategy=request.strategy.value,
                    outcome=RoutingOutcome.CACHE_HIT,
                    latency_ms=routing_latency,
                    input_tokens=cached.input_tokens,
                    output_tokens=cached.output_tokens,
                    cost_usd=0.0,
                    cache_hit=True,
                ))
                return RoutingResult(
                    request_id=request_id,
                    selected_provider=get_provider(cached.provider_id),
                    fallback_chain=[],
                    strategy_used=request.strategy,
                    from_cache=True,
                    cached_response=cached.response,
                    estimated_cost_usd=0.0,
                    routing_latency_ms=routing_latency,
                )

        # ── Step 2: Budget check ──────────────────────────────────────────
        budget_warning = False
        estimated_cost = 0.0
        try:
            # Estimate cost using cheapest eligible provider
            eligible_preview = self._selector.filter_eligible(request)
            if eligible_preview:
                estimated_cost = min(
                    p.estimate_cost(request.estimated_input_tokens, request.estimated_output_tokens)
                    for p in eligible_preview
                )

            action = token_budget_manager.check_and_consume(
                entity_id=request.user_id,
                estimated_input_tokens=request.estimated_input_tokens,
                estimated_output_tokens=request.estimated_output_tokens,
                cost_usd=estimated_cost,
            )
            if action == BudgetAction.WARN:
                budget_warning = True
                logger.warning("Budget soft limit approaching for user '%s'", request.user_id)
            elif action == BudgetAction.BLOCK:
                raise BudgetExceededError(request.user_id, None, 0, 0)

        except BudgetExceededError:
            routing_telemetry.record_event(RoutingEvent(
                request_id=request_id, ts=start_ts,
                user_id=request.user_id, org_id=request.org_id,
                selected_provider=None, candidate_providers=[],
                routing_strategy=request.strategy.value,
                outcome=RoutingOutcome.BUDGET_EXCEEDED,
                latency_ms=(time.time() - start_ts) * 1000,
                input_tokens=0, output_tokens=0, cost_usd=0.0,
            ))
            raise

        # ── Step 3: Provider selection ────────────────────────────────────
        eligible = self._selector.filter_eligible(request)

        # Honor model_hint if specified
        if request.model_hint:
            hinted = get_provider(request.model_hint)
            if hinted and hinted.enabled:
                cb = circuit_registry.get(hinted.id)
                if cb.state.value != "open":
                    # Prefer hinted provider, put rest in fallback
                    rest = [p for p in eligible if p.id != hinted.id]
                    routing_latency = (time.time() - start_ts) * 1000
                    return RoutingResult(
                        request_id=request_id,
                        selected_provider=hinted,
                        fallback_chain=rest,
                        strategy_used=request.strategy,
                        estimated_cost_usd=hinted.estimate_cost(
                            request.estimated_input_tokens, request.estimated_output_tokens
                        ),
                        budget_warning=budget_warning,
                        routing_latency_ms=routing_latency,
                        candidates_evaluated=[p.id for p in eligible],
                    )

        if not eligible:
            routing_latency = (time.time() - start_ts) * 1000
            routing_telemetry.record_event(RoutingEvent(
                request_id=request_id, ts=start_ts,
                user_id=request.user_id, org_id=request.org_id,
                selected_provider=None, candidate_providers=[],
                routing_strategy=request.strategy.value,
                outcome=RoutingOutcome.NO_ELIGIBLE_PROVIDER,
                latency_ms=routing_latency,
                input_tokens=0, output_tokens=0, cost_usd=0.0,
                error_message="No eligible providers after filtering",
            ))
            return RoutingResult(
                request_id=request_id,
                selected_provider=None,
                fallback_chain=[],
                strategy_used=request.strategy,
                routing_latency_ms=routing_latency,
            )

        selected, fallback = self._selector.select(eligible, request)

        # ── Step 4: Build fallback chain ──────────────────────────────────
        # Include model_hint-specific fallbacks if configured
        if request.strategy == RoutingStrategy.FAILOVER:
            chain_key = "premium_chain"
            if request.max_latency_ms and request.max_latency_ms < 500:
                chain_key = "speed_chain"
            elif request.preferred_tier == ProviderTier.ECONOMY:
                chain_key = "economy_chain"

            chain_ids = self._fallback_configs.get(chain_key, [])
            ordered_fallback = []
            for pid in chain_ids:
                provider = get_provider(pid)
                if provider and provider.id != (selected.id if selected else ""):
                    cb = circuit_registry.get(pid)
                    if cb.state.value != "open":
                        ordered_fallback.append(provider)
            fallback = ordered_fallback if ordered_fallback else fallback

        routing_latency = (time.time() - start_ts) * 1000
        est_cost = selected.estimate_cost(
            request.estimated_input_tokens, request.estimated_output_tokens
        ) if selected else 0.0

        return RoutingResult(
            request_id=request_id,
            selected_provider=selected,
            fallback_chain=fallback,
            strategy_used=request.strategy,
            score=self._selector.score_provider(selected, request) if selected else 0.0,
            from_cache=False,
            estimated_cost_usd=est_cost,
            budget_warning=budget_warning,
            routing_latency_ms=routing_latency,
            candidates_evaluated=[p.id for p in eligible],
        )

    def record_outcome(
        self,
        result: RoutingResult,
        request: RoutingRequest,
        success: bool,
        actual_latency_ms: float,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        error: Optional[str] = None,
        response: Optional[dict] = None,
    ):
        """
        Called after the actual LLM call to record outcome and update
        provider health, circuit breakers, and telemetry.
        """
        if not result.selected_provider:
            return

        provider = result.selected_provider
        cb = circuit_registry.get(provider.id)

        if success:
            cb.record_success()
            provider.health.record_success(actual_latency_ms)

            # Cache the response if eligible
            if (
                response
                and not request.stream
                and request.temperature <= 0.1
                and not result.from_cache
            ):
                cache_key = inference_cache.build_cache_key(
                    model=request.model_hint or provider.id,
                    messages=request.messages,
                    temperature=request.temperature,
                    max_tokens=request.max_tokens,
                    system=request.system_prompt,
                )
                inference_cache.set(
                    key=cache_key,
                    response=response,
                    provider_id=provider.id,
                    model=request.model_hint or provider.id,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cost_usd=cost_usd,
                )
        else:
            cb.record_failure(error or "unknown")
            provider.health.record_failure(error or "unknown")

        outcome = RoutingOutcome.SUCCESS if success else RoutingOutcome.ERROR
        if result.from_cache:
            outcome = RoutingOutcome.CACHE_HIT

        routing_telemetry.record_event(RoutingEvent(
            request_id=result.request_id,
            ts=time.time(),
            user_id=request.user_id,
            org_id=request.org_id,
            selected_provider=provider.id,
            candidate_providers=result.candidates_evaluated,
            routing_strategy=result.strategy_used.value,
            outcome=outcome,
            latency_ms=actual_latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            cache_hit=result.from_cache,
            fallback_chain=[p.id for p in result.fallback_chain],
            error_message=error,
        ))

    def get_fallback_chain_for(self, chain_name: str) -> List[Provider]:
        """Return configured fallback chain as Provider objects"""
        ids = self._fallback_configs.get(chain_name, [])
        providers = []
        for pid in ids:
            p = get_provider(pid)
            if p:
                providers.append(p)
        return providers

    def system_status(self) -> dict:
        return {
            "routing_engine": "healthy",
            "telemetry": routing_telemetry.global_stats(),
            "cache": inference_cache.stats(),
            "circuit_breakers": circuit_registry.all_statuses(),
            "provider_stats": routing_telemetry.provider_stats(),
        }


# Module-level singleton
routing_engine = RoutingEngine()
