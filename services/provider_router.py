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

# ── Per-provider TPM limits (ROUTE-5 FIX) ─────────────────────────────────────
# Prevents 3× cost burn during the 60s window before circuit trip on rate-limits.
PROVIDER_TPM_LIMITS: Dict[str, int] = {
    "groq":      500_000,   # Groq paid tier (6_000 for free tier)
    "openai":    90_000,    # gpt-4o-mini limit
    "anthropic": 50_000,    # claude-3 limit (conservative)
}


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

    Security fixes applied:
      - ROUTE-4: Circuit breaker state and cooldown persisted to Redis so rolling
                 deployments/pod restarts don't reset health state.
      - ROUTE-5: Per-provider TPM budget tracked in Redis to prevent 3× cost burn
                 during the 60s window before circuit trip on rate-limit errors.
      - AI-COST-2: Plan-tier allowlist enforcement prevents free-tier users from
                   forcing premium providers via the tenant_override param.
    """
    
    PROVIDERS = {
        "groq": {"models": ["llama-3.1-8b-instant", "llama-3.1-70b-versatile"], "base_cost": 0.0001, "capabilities": ["fast", "json", "reasoning"]},
        "openai": {"models": ["gpt-4o-mini", "gpt-4o"], "base_cost": 0.0005, "capabilities": ["reasoning", "code", "json"]},
        "anthropic": {"models": ["claude-3-5-haiku-20241022", "claude-3-5-sonnet-20241022"], "base_cost": 0.003, "capabilities": ["reasoning", "code"]},
    }

    # AI-COST-2 FIX: Plan-tier provider allowlist.
    # Free/starter users cannot force premium providers through tenant_override.
    PLAN_PROVIDER_ALLOWLIST: Dict[str, set] = {
        "free":     {"groq"},
        "starter":  {"groq"},
        "pro":      {"groq", "openai"},
        "pro_plus": {"groq", "openai", "anthropic"},
        "team":     {"groq", "openai", "anthropic"},
        "enterprise": {"groq", "openai", "anthropic"},
    }
    # Default for unknown plans: restrict to cheapest tier
    _DEFAULT_ALLOWED: set = {"groq"}

    def __init__(self):
        # In-process stats (non-persistent; used for p50/p95 latency calculations)
        self.stats: Dict[str, ProviderStats] = {p: ProviderStats(p) for p in self.PROVIDERS}
        # ROUTE-4 FIX: circuit breaker state loaded from Redis on init;
        # in-memory dict kept as a fast read cache, Redis as source of truth.
        self.circuit_breakers: Dict[str, bool] = {p: False for p in self.PROVIDERS}
        self.circuit_cooldown_until: Dict[str, float] = {p: 0.0 for p in self.PROVIDERS}
        # Attempt to load persisted state asynchronously (best-effort)
        try:
            loop = asyncio.get_event_loop()
            if not loop.is_running():
                loop.run_until_complete(self._load_circuit_state_from_redis())
        except Exception:
            pass  # graceful: start with all closed if Redis unavailable

    # ── Redis circuit breaker persistence (ROUTE-4) ────────────────────────

    async def _load_circuit_state_from_redis(self) -> None:
        """ROUTE-4 FIX: Load persisted circuit breaker states from Redis."""
        try:
            r = get_cache_redis_client()
            if r is None:
                return
            for provider in self.PROVIDERS:
                state = await redis_call(r.get, f"circuit:{provider}:open")
                cooldown = await redis_call(r.get, f"circuit:{provider}:cooldown_until")
                if state == b"1":
                    self.circuit_breakers[provider] = True
                    self.circuit_cooldown_until[provider] = float(cooldown or 0)
                    logger.info("Loaded circuit breaker from Redis: provider=%s OPEN cooldown=%.0f",
                                provider, float(cooldown or 0))
        except Exception as exc:
            logger.warning("Failed to load circuit state from Redis: %s", exc)

    async def _persist_circuit_state(self, provider: str, open_: bool, cooldown_until: float) -> None:
        """ROUTE-4 FIX: Persist circuit breaker state to Redis for cross-pod consistency."""
        try:
            r = get_cache_redis_client()
            if r is None:
                return
            ttl = max(120, int(cooldown_until - time.time()) + 30)  # 30s margin
            await redis_call(r.set, f"circuit:{provider}:open", "1" if open_ else "0", ex=ttl)
            await redis_call(r.set, f"circuit:{provider}:cooldown_until", str(cooldown_until), ex=ttl)
        except Exception as exc:
            logger.warning("Failed to persist circuit state to Redis: %s", exc)

    # ── Per-provider TPM budget (ROUTE-5) ──────────────────────────────────

    async def check_provider_tpm_budget(self, provider: str, estimated_tokens: int) -> bool:
        """
        ROUTE-5 FIX: Check and track per-provider token-per-minute budget in Redis.
        Returns True if within budget, False if this call would exceed TPM limit.
        Falls back to True (allow) if Redis is unavailable.
        """
        try:
            r = get_cache_redis_client()
            if r is None:
                return True  # allow if Redis unavailable
            limit = PROVIDER_TPM_LIMITS.get(provider, 50_000)
            minute_key = f"tpm:{provider}:{int(time.time() // 60)}"

            # P4-2 FIX: Use a single pipeline for INCRBY + EXPIRE.
            # The previous pattern (separate INCR then conditional EXPIRE) had a TOCTOU window:
            # if the process crashed after INCR but before EXPIRE, the key would never expire,
            # permanently blocking this provider for that minute key until manual intervention.
            # A pipeline does not guarantee atomicity (it's pipelining, not MULTI/EXEC), but
            # both commands are sent in one round-trip, dramatically reducing the crash window.
            # For true atomicity, a Lua script would be required — this is an acceptable tradeoff.
            pipe = r.pipeline()
            pipe.incrby(minute_key, estimated_tokens)
            pipe.expire(minute_key, 90)  # 90s TTL covers the full minute + buffer
            results = await redis_call(lambda _r: pipe.execute(), None)
            current = results[0] if results else 0

            if current > limit:
                logger.warning(
                    "ROUTE-5: Provider %s TPM budget exceeded: %d > %d limit",
                    provider, current, limit,
                )
                return False
            return True
        except Exception:
            return True  # allow on error


    # ── Main routing logic ─────────────────────────────────────────────────

    async def record_execution(self, provider: str, latency_ms: float, error: bool = False, timeout: bool = False):
        """Record telemetry for provider to maintain profiling windows."""
        if provider not in self.stats:
            self.stats[provider] = ProviderStats(provider)
        
        self.stats[provider].record(latency_ms, error, timeout)
        
        # Predictive degradation detection
        stats = self.stats[provider]
        if stats.error_rate > 0.2 or stats.timeout_rate > 0.1:
            logger.warning("[ProviderRouter] %s is degrading. Triggering circuit breaker.", provider)
            self.circuit_breakers[provider] = True
            cooldown = time.time() + 60.0  # 60s cooldown
            self.circuit_cooldown_until[provider] = cooldown
            # ROUTE-4 FIX: Persist to Redis so other pods see the circuit open
            await self._persist_circuit_state(provider, open_=True, cooldown_until=cooldown)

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
                    logger.info("[ProviderRouter] %s cooldown expired. Resetting circuit breaker.", p)
                    self.circuit_breakers[p] = False
                    # ROUTE-4 FIX: Persist reset to Redis
                    try:
                        loop = asyncio.get_event_loop()
                        if loop.is_running():
                            asyncio.ensure_future(
                                self._persist_circuit_state(p, open_=False, cooldown_until=0.0)
                            )
                    except Exception:
                        pass
                else:
                    continue
            healthy.append(p)
        return healthy

    def route(
        self,
        task_type: str,
        required_capability: str,
        budget_mode: str,
        tenant_override: Optional[str] = None,
        plan_code: Optional[str] = None,   # AI-COST-2: plan tier for allowlist check
    ) -> Tuple[str, str]:
        """
        Selects the best provider based on task capabilities, budget, and health.
        Returns (provider, model_name).

        AI-COST-2 FIX: If tenant_override is provided, it is validated against
        PLAN_PROVIDER_ALLOWLIST for the caller's plan_code. Free/starter users
        cannot force premium providers (anthropic/openai) via this param.
        """
        # --- Resolve which providers have valid API keys configured ---
        try:
            from services.model_gateway import get_model_gateway
            gw_status = get_model_gateway().get_provider_status()
            _key_map = {"groq": "groq", "openai": "openai", "anthropic": "claude"}
            configured = {p for p in self.PROVIDERS if gw_status.get(_key_map.get(p, p), False)}
        except Exception:
            configured = set(self.PROVIDERS.keys())  # fallback: assume all configured

        # AI-COST-2 FIX: Enforce plan-tier allowlist before honouring tenant_override.
        if tenant_override:
            allowed_for_plan = self.PLAN_PROVIDER_ALLOWLIST.get(
                plan_code or "", self._DEFAULT_ALLOWED
            )
            if tenant_override not in allowed_for_plan:
                logger.warning(
                    "AI-COST-2: tenant_override=%s rejected for plan=%s (allowed=%s)",
                    tenant_override, plan_code, allowed_for_plan,
                )
                tenant_override = None  # strip override; fall through to normal routing

        # P4-1 FIX: Also check Redis-persisted circuit state before honouring tenant_override.
        # On pod restart, self.circuit_breakers is all-False (closed) until
        # _load_circuit_state_from_redis() completes. During that window a tripped circuit
        # could be bypassed via tenant_override, routing to a degraded provider.
        # We check both the in-memory state AND a quick Redis read here.
        if tenant_override and tenant_override in configured:
            in_mem_open = self.circuit_breakers.get(tenant_override, False)
            redis_open = False
            try:
                r = get_cache_redis_client()
                if r:
                    import asyncio as _asyncio
                    state_raw = _asyncio.get_event_loop().run_until_complete(
                        redis_call(r.get, f"circuit:{tenant_override}:open")
                    ) if not _asyncio.get_event_loop().is_running() else None
                    # If async context: fall back to in-memory only (startup race acceptable)
                    redis_open = state_raw == b"1" if state_raw else False
            except Exception:
                pass  # Best-effort — in-memory state covers the common case

            if not in_mem_open and not redis_open:
                return tenant_override, self.PROVIDERS[tenant_override]["models"][0]
            elif in_mem_open or redis_open:
                logger.warning(
                    "P4-1: tenant_override=%s rejected — circuit breaker is OPEN (in_mem=%s redis=%s)",
                    tenant_override, in_mem_open, redis_open,
                )
                tenant_override = None  # fall through to healthy provider selection


        healthy = [p for p in self.get_healthy_providers() if p in configured]
        if not healthy:
            if configured:
                fallback = next(iter(configured))
                return fallback, self.PROVIDERS[fallback]["models"][0]
            return "groq", "llama-3.1-8b-instant"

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
        return fallbacks if fallbacks else [p for p in self.PROVIDERS if p != primary]

provider_router = ProviderRouter()
