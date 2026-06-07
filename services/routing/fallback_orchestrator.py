"""
Fallback Orchestrator — Multi-Tier Provider Failover

Builds and executes fallback chains for provider failures.

Chain construction rules (in priority order):
  1. Primary: highest-weight eligible provider for the target tier
  2. Same-tier fallbacks: remaining eligible providers in same tier
  3. Tier-up fallbacks: if primary is cheap, add mid as fallback
  4. Tier-down fallbacks: if all same-tier fail, fall to cheap (for quality tiers)
  5. Emergency fallback: always one Groq cheap model at the end of every chain

Execution:
  - On 5xx or timeout: move to next in chain
  - On 4xx (bad request): stop chain — likely a request issue, not provider issue
  - On circuit open: skip provider, continue chain
  - Record result in registry for circuit breaker + weight adjustment
  - Track which fallback level was used in routing telemetry

Retry semantics:
  - Each provider attempt has its own timeout (from SLO p95)
  - Total chain timeout enforced (default: 30s)
  - Exponential backoff between attempts: 100ms, 300ms, 600ms
  - Idempotent: failed attempts are re-presented with same request_id
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from services.routing.provider_registry import (
    ProviderSpec, ModelPricing, CircuitState, get_registry
)
from services.routing.dynamic_weighter import WeightedProvider, get_weighter

logger = logging.getLogger(__name__)


# ── Retry backoff schedule ─────────────────────────────────────────────────
BACKOFF_MS = [100, 300, 600, 1200]   # ms between attempts
MAX_CHAIN_TIMEOUT_S = 30             # total timeout for entire chain


# ── Data classes ───────────────────────────────────────────────────────────

@dataclass
class FallbackCandidate:
    provider_id:  str
    model_id:     str
    tier:         str
    weight:       float
    fallback_level: int   # 0=primary, 1=same-tier, 2=tier-up, 3=tier-down, 4=emergency


@dataclass
class AttemptResult:
    provider_id:   str
    model_id:      str
    fallback_level: int
    success:       bool
    latency_ms:    float
    error_type:    Optional[str]    # "5xx" | "4xx" | "timeout" | "circuit_open" | None
    error_detail:  Optional[str]
    should_continue: bool           # False = stop chain (non-retriable)


@dataclass
class FallbackReport:
    """Full report of the fallback execution."""
    request_id:     str
    tier:           str
    total_attempts: int
    final_provider: Optional[str]
    final_model:    Optional[str]
    final_level:    int             # which fallback level succeeded
    chain:          List[AttemptResult]
    total_latency_ms: float
    degraded:       bool            # True if we fell below intended tier
    chain_exhausted: bool


# ── Fallback Chain Builder ─────────────────────────────────────────────────

class FallbackChainBuilder:
    """Constructs provider fallback chains for a given tier."""

    TIER_ORDER = ["cheap", "mid", "high"]

    def build(
        self,
        tier: str,
        exclude_provider: Optional[str] = None,
        preferred_provider: Optional[str] = None,
        policy: Optional[str] = None,
    ) -> List[FallbackCandidate]:
        """
        Build a fallback chain:
        [primary] → [same-tier alternatives] → [tier-up/down] → [emergency]
        """
        registry = get_registry()
        weighter = get_weighter()
        weighted = weighter.compute_weights(tier)

        from services.routing.policy_config import get_policy_engine
        policy_engine = get_policy_engine()
        active_policy = policy_engine.get_policy(policy)

        # Filter out blocked providers from weighted
        weighted = [
            w for w in weighted
            if not (registry.get(w.provider_id) and active_policy.is_provider_blocked(registry.get(w.provider_id)))
        ]

        exclude = {exclude_provider} if exclude_provider else set()
        chain: List[FallbackCandidate] = []

        # Level 0: Primary (highest weight, preferred provider first if specified)
        primary = self._pick_primary(weighted, preferred_provider, exclude)
        if primary:
            chain.append(FallbackCandidate(
                provider_id=primary.provider_id,
                model_id=primary.model_id,
                tier=tier, weight=primary.final_weight, fallback_level=0,
            ))
            exclude.add(f"{primary.provider_id}:{primary.model_id}")

        # Level 1: Same-tier alternatives
        for w in weighted:
            key = f"{w.provider_id}:{w.model_id}"
            if key not in exclude and w.is_eligible and len(chain) < 3:
                chain.append(FallbackCandidate(
                    provider_id=w.provider_id, model_id=w.model_id,
                    tier=tier, weight=w.final_weight, fallback_level=1,
                ))
                exclude.add(key)

        # Level 2: Tier-adjacent fallback
        tier_idx = self.TIER_ORDER.index(tier) if tier in self.TIER_ORDER else 1
        for adj_tier in self._adjacent_tiers(tier_idx):
            adj_weighted = weighter.compute_weights(adj_tier)
            # Filter adjacent tier based on policy
            adj_weighted = [
                w for w in adj_weighted
                if not (registry.get(w.provider_id) and active_policy.is_provider_blocked(registry.get(w.provider_id)))
            ]
            for w in adj_weighted[:2]:   # at most 2 from adjacent tier
                key = f"{w.provider_id}:{w.model_id}"
                if key not in exclude and w.is_eligible:
                    chain.append(FallbackCandidate(
                        provider_id=w.provider_id, model_id=w.model_id,
                        tier=adj_tier, weight=w.final_weight, fallback_level=2,
                    ))
                    exclude.add(key)
                    break   # one per adjacent tier

        # Level 4: Emergency fallback — always append a cheap model.
        # If llama-3.1-8b is already in the chain, use gemma2-9b-it instead
        # so the chain always terminates with a known-cheap reliable option.
        # If groq is blocked, find the cheapest eligible non-blocked provider.
        emergency_provider = "groq"
        emergency_model = "llama-3.1-8b-instant"
        emergency_alt_model = "gemma2-9b-it"

        if registry.get("groq") and active_policy.is_provider_blocked(registry.get("groq")):
            cheap_weighted = weighter.compute_weights("cheap")
            cheap_eligible = [
                w for w in cheap_weighted
                if w.is_eligible and not (registry.get(w.provider_id) and active_policy.is_provider_blocked(registry.get(w.provider_id)))
            ]
            if cheap_eligible:
                emergency_provider = cheap_eligible[0].provider_id
                emergency_model = cheap_eligible[0].model_id
                emergency_alt_model = cheap_eligible[0].model_id
            else:
                emergency_provider = None

        if emergency_provider:
            primary_emergency = f"{emergency_provider}:{emergency_model}"
            alt_emergency     = f"{emergency_provider}:{emergency_alt_model}"
            if primary_emergency not in exclude:
                chain.append(FallbackCandidate(
                    provider_id=emergency_provider, model_id=emergency_model,
                    tier="cheap", weight=0.01, fallback_level=4,
                ))
            elif alt_emergency not in exclude:
                chain.append(FallbackCandidate(
                    provider_id=emergency_provider, model_id=emergency_alt_model,
                    tier="cheap", weight=0.01, fallback_level=4,
                ))
            else:
                # Both already in chain — tag the last cheap entry as emergency
                for c in reversed(chain):
                    if c.provider_id == emergency_provider and c.tier == "cheap":
                        c.fallback_level = 4
                        break

        return chain

    def _pick_primary(
        self,
        weighted: List[WeightedProvider],
        preferred: Optional[str],
        exclude: set,
    ) -> Optional[WeightedProvider]:
        # Try preferred provider first
        if preferred:
            for w in weighted:
                if w.provider_id == preferred and w.is_eligible:
                    return w
        # Fall back to highest weight
        for w in weighted:
            key = f"{w.provider_id}:{w.model_id}"
            if key not in exclude and w.is_eligible:
                return w
        return None

    def _adjacent_tiers(self, tier_idx: int) -> List[str]:
        """Return adjacent tiers to try if same-tier exhausted. Prefer cheaper."""
        result = []
        if tier_idx > 0:
            result.append(self.TIER_ORDER[tier_idx - 1])   # cheaper first
        if tier_idx < len(self.TIER_ORDER) - 1:
            result.append(self.TIER_ORDER[tier_idx + 1])   # more expensive second
        return result


# ── Fallback Orchestrator ──────────────────────────────────────────────────

class FallbackOrchestrator:
    """
    Executes a provider chain with automatic failover.

    The caller provides an `executor` coroutine that takes
    (provider_id, model_id, request_context) and raises on failure.

    Example:
        async def executor(provider_id, model_id, ctx):
            return await gateway.call(provider_id, model_id, ctx["messages"])

        report, result = await orchestrator.execute(
            tier="mid",
            request_id="req_abc",
            executor=executor,
            request_context={"messages": [...], "max_tokens": 512},
        )
    """

    def __init__(self) -> None:
        self._builder = FallbackChainBuilder()

    async def execute(
        self,
        tier: str,
        request_id: str,
        executor: Callable,              # async fn(provider_id, model_id, ctx) -> Any
        request_context: Dict[str, Any],
        preferred_provider: Optional[str] = None,
        timeout_s: float = MAX_CHAIN_TIMEOUT_S,
        policy: Optional[str] = None,
    ) -> Tuple[FallbackReport, Optional[Any]]:
        """
        Execute with fallback chain. Returns (FallbackReport, result | None).
        """
        registry = get_registry()
        chain = self._builder.build(tier, preferred_provider=preferred_provider, policy=policy)
        attempt_results: List[AttemptResult] = []
        chain_start = time.monotonic()
        result = None
        final_provider = None
        final_model = None
        final_level = -1

        for i, candidate in enumerate(chain):
            elapsed = time.monotonic() - chain_start
            if elapsed >= timeout_s:
                logger.warning("fallback_chain.timeout request_id=%s elapsed=%.2fs", request_id, elapsed)
                break

            # Apply backoff between attempts
            if i > 0:
                backoff_ms = BACKOFF_MS[min(i - 1, len(BACKOFF_MS) - 1)]
                remaining = timeout_s - elapsed
                wait_s = min(backoff_ms / 1000, remaining * 0.1)
                if wait_s > 0:
                    await asyncio.sleep(wait_s)

            # Skip if circuit open
            spec = registry.get(candidate.provider_id)
            if spec and spec.reliability.circuit_state == CircuitState.OPEN:
                attempt_results.append(AttemptResult(
                    provider_id=candidate.provider_id,
                    model_id=candidate.model_id,
                    fallback_level=candidate.fallback_level,
                    success=False,
                    latency_ms=0,
                    error_type="circuit_open",
                    error_detail="Circuit breaker open",
                    should_continue=True,
                ))
                continue

            # Attempt execution with per-provider timeout
            provider_timeout = _provider_timeout(candidate.provider_id, tier)
            attempt_start = time.monotonic()

            try:
                result = await asyncio.wait_for(
                    executor(candidate.provider_id, candidate.model_id, request_context),
                    timeout=min(provider_timeout, timeout_s - (time.monotonic() - chain_start)),
                )
                latency_ms = (time.monotonic() - attempt_start) * 1000
                registry.record_call_result(candidate.provider_id, success=True, latency_ms=latency_ms)
                registry.update_latency(
                    candidate.provider_id,
                    p50=latency_ms * 0.8,   # approximate p50 from single sample
                    p95=latency_ms,
                    p99=latency_ms * 1.3,
                )
                attempt_results.append(AttemptResult(
                    provider_id=candidate.provider_id,
                    model_id=candidate.model_id,
                    fallback_level=candidate.fallback_level,
                    success=True,
                    latency_ms=round(latency_ms, 2),
                    error_type=None,
                    error_detail=None,
                    should_continue=False,
                ))
                final_provider = candidate.provider_id
                final_model = candidate.model_id
                final_level = candidate.fallback_level
                logger.debug(
                    "fallback_attempt.success provider=%s model=%s level=%d latency=%.0fms",
                    candidate.provider_id, candidate.model_id, candidate.fallback_level, latency_ms,
                )
                break   # success — stop chain

            except asyncio.TimeoutError:
                latency_ms = (time.monotonic() - attempt_start) * 1000
                registry.record_call_result(candidate.provider_id, success=False, latency_ms=latency_ms)
                attempt_results.append(AttemptResult(
                    provider_id=candidate.provider_id,
                    model_id=candidate.model_id,
                    fallback_level=candidate.fallback_level,
                    success=False, latency_ms=round(latency_ms, 2),
                    error_type="timeout",
                    error_detail=f"Timed out after {provider_timeout:.1f}s",
                    should_continue=True,
                ))
                logger.warning("fallback_attempt.timeout provider=%s", candidate.provider_id)

            except Exception as exc:
                latency_ms = (time.monotonic() - attempt_start) * 1000
                err_str = str(exc)
                error_type, should_continue = _classify_error(err_str)
                registry.record_call_result(candidate.provider_id, success=not should_continue, latency_ms=latency_ms)
                attempt_results.append(AttemptResult(
                    provider_id=candidate.provider_id,
                    model_id=candidate.model_id,
                    fallback_level=candidate.fallback_level,
                    success=False, latency_ms=round(latency_ms, 2),
                    error_type=error_type,
                    error_detail=err_str[:200],
                    should_continue=should_continue,
                ))
                logger.warning(
                    "fallback_attempt.error provider=%s error_type=%s detail=%s",
                    candidate.provider_id, error_type, err_str[:80],
                )
                if not should_continue:
                    break   # 4xx — don't retry

        total_latency_ms = (time.monotonic() - chain_start) * 1000
        succeeded = result is not None
        report = FallbackReport(
            request_id=request_id,
            tier=tier,
            total_attempts=len(attempt_results),
            final_provider=final_provider,
            final_model=final_model,
            final_level=final_level,
            chain=attempt_results,
            total_latency_ms=round(total_latency_ms, 2),
            degraded=final_level > 0 if succeeded else False,
            chain_exhausted=not succeeded,
        )
        _emit_fallback_metrics(report)
        return report, result


# ── Helpers ────────────────────────────────────────────────────────────────

def _provider_timeout(provider_id: str, tier: str) -> float:
    """Per-provider timeout based on p99 SLO + buffer."""
    registry = get_registry()
    spec = registry.get(provider_id)
    if not spec:
        return 10.0
    return max(5.0, spec.latency.p99_ms / 1000 * 1.5)   # 50% buffer over p99


def _classify_error(error_str: str) -> Tuple[str, bool]:
    """
    Returns (error_type, should_continue).
    4xx errors are non-retriable (bad request).
    5xx / connection / timeout errors are retriable.
    """
    err_lower = error_str.lower()
    if any(x in err_lower for x in ["400", "401", "403", "422", "bad request", "invalid"]):
        return "4xx", False
    if any(x in err_lower for x in ["429", "rate limit", "quota"]):
        return "rate_limited", True
    if any(x in err_lower for x in ["500", "502", "503", "504", "server error", "overloaded"]):
        return "5xx", True
    if any(x in err_lower for x in ["connection", "network", "connect"]):
        return "network", True
    return "unknown", True


def _emit_fallback_metrics(report: FallbackReport) -> None:
    """Emit Prometheus counters for fallback analytics."""
    try:
        from services.observability import get_or_create_counter, get_or_create_gauge
        counter = get_or_create_counter(
            "routing_fallback_total",
            "Provider fallback events",
            ["tier", "final_level", "chain_exhausted"],
        )
        counter.labels(
            tier=report.tier,
            final_level=str(report.final_level),
            chain_exhausted=str(report.chain_exhausted).lower(),
        ).inc()
    except Exception:
        pass


# ── Singleton ─────────────────────────────────────────────────────────────
_orchestrator: Optional[FallbackOrchestrator] = None


def get_fallback_orchestrator() -> FallbackOrchestrator:
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = FallbackOrchestrator()
    return _orchestrator
