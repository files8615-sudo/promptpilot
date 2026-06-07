"""
Adaptive Model Router -- System 3: Feedback Loop

Upgrades the static heuristic router with live feedback signals.

Problem:
    Static routing (score -> tier) cannot react to:
    - Provider outages (retry rate spikes)
    - Quality degradation (user dissatisfaction)
    - Cost budget pressure

Solution:
    Rolling-window metrics per tier tracked in Redis:
    - success_rate: % of requests that completed without retry
    - retry_rate:   % of requests that triggered ≥1 retry
    - avg_latency:  EWMA latency in ms
    - user_signal:  negative feedback count (thumbs-down, re-prompts)

    Routing weight adjustment:
    if retry_rate("cheap") > 15%:
        shift 30% of "cheap" traffic -> "mid"
    if retry_rate("high") > 10%:
        shift traffic to best-performing "high" fallback
    if user_negative_signal > threshold:
        bump tier up for that complexity band

    Weights are stored in Redis (global across pods, TTL=10min).
    When Redis is unavailable, falls back to the static router.

Redis schema:
    adaptive_routing:metrics:{tier}:{window}  HASH {success, fail, retry, latency_sum, count}
    adaptive_routing:weights                  HASH {cheap_shift, mid_shift, high_shift}
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import os
import time
from dataclasses import dataclass, field
from typing import Optional

from services.degradation_manager import get_degradation_manager
from services.stability_rate_limiter import ChangeCategory, get_stability_limiter

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
METRICS_WINDOW_SEC = int(os.getenv("ADAPTIVE_ROUTER_WINDOW", "300"))  # 5-min rolling window
SHIFT_CHEAP_RETRY_THRESHOLD = float(os.getenv("ADAPTIVE_SHIFT_CHEAP_RETRY", "0.15"))
SHIFT_HIGH_RETRY_THRESHOLD = float(os.getenv("ADAPTIVE_SHIFT_HIGH_RETRY", "0.10"))
SHIFT_AMOUNT = float(os.getenv("ADAPTIVE_SHIFT_AMOUNT", "0.30"))  # 30% traffic shift
MIN_SAMPLES_FOR_ADJUSTMENT = int(os.getenv("ADAPTIVE_MIN_SAMPLES", "20"))
WEIGHTS_TTL = int(os.getenv("ADAPTIVE_WEIGHTS_TTL", "600"))  # 10 minutes

# ── v2.2.0: Model-Level Failover Map ─────────────────────────
# When a specific model's circuit breaker is OPEN, route to the
# best available fallback for that task mode -- not the whole provider.
#
# Structure: { model_name: { mode: fallback_model } }
MODEL_FAILOVER_MAP: dict[str, dict[str, str]] = {
    # OpenAI
    "gpt-4-turbo": {
        "architect": "claude-3-5-sonnet-20241022",
        "pro":       "gpt-3.5-turbo",
        "auto":      "gpt-3.5-turbo",
        "fast":      "claude-haiku",
    },
    "gpt-4o": {
        "architect": "claude-3-5-sonnet-20241022",
        "pro":       "gpt-3.5-turbo",
        "auto":      "gpt-3.5-turbo",
        "fast":      "claude-haiku",
    },
    "gpt-3.5-turbo": {
        "architect": "claude-3-sonnet-20240229",
        "pro":       "llama-3.1-8b-instant",
        "auto":      "llama-3.1-8b-instant",
        "fast":      "llama-3.1-8b-instant",
    },
    # Anthropic
    "claude-3-5-sonnet-20241022": {
        "architect": "gpt-4-turbo",
        "pro":       "claude-3-haiku-20240307",
        "auto":      "claude-3-haiku-20240307",
        "fast":      "llama-3.1-8b-instant",
    },
    "claude-3-opus-20240229": {
        "architect": "gpt-4-turbo",
        "pro":       "claude-3-5-sonnet-20241022",
        "auto":      "claude-3-5-sonnet-20241022",
        "fast":      "claude-3-haiku-20240307",
    },
}


async def get_model_with_failover(preferred_model: str, mode: str) -> str:
    """
    v2.2.0 -- Model-level circuit breaker aware routing.

    Returns the preferred model if its circuit is CLOSED.
    Falls back to the best alternative per mode if it is OPEN.

    This prevents a single failing model from blocking an entire provider.
    """
    from services.circuit_breaker import get_circuit_breaker

    mode_key = mode.lower()
    cb = get_circuit_breaker(provider="model", model=preferred_model)
    can_use = await cb.can_request()

    if can_use:
        return preferred_model

    # Circuit is OPEN -- look up mode-specific fallback
    fallback_map = MODEL_FAILOVER_MAP.get(preferred_model, {})
    fallback = fallback_map.get(mode_key) or fallback_map.get("auto")

    if fallback:
        logger.warning(
            "ModelFailover: circuit OPEN for model=%s mode=%s -> using fallback=%s",
            preferred_model, mode, fallback,
        )
        return fallback

    # No configured fallback -- return preferred and let the caller handle the error
    logger.warning(
        "ModelFailover: circuit OPEN for model=%s but no fallback configured for mode=%s. "
        "Attempting original model anyway.",
        preferred_model, mode,
    )
    return preferred_model




# ── Lua script: atomic metrics recording ─────────────────────
_RECORD_METRICS_LUA = """
local key = KEYS[1]
local outcome   = ARGV[1]   -- "success" | "fail" | "retry"
local latency   = tonumber(ARGV[2])
local ttl       = tonumber(ARGV[3])

redis.call('HINCRBY', key, 'count', 1)
redis.call('HINCRBY', key, outcome, 1)
redis.call('HINCRBY', key, 'latency_sum', latency)
redis.call('EXPIRE', key, ttl)

return redis.call('HGETALL', key)
"""


@dataclass
class TierMetrics:
    """Rolling-window metrics for a model tier."""
    total: int = 0
    success: int = 0
    fail: int = 0
    retry: int = 0
    latency_sum_ms: int = 0

    @property
    def success_rate(self) -> float:
        return self.success / max(self.total, 1)

    @property
    def retry_rate(self) -> float:
        return self.retry / max(self.total, 1)

    @property
    def fail_rate(self) -> float:
        return self.fail / max(self.total, 1)

    @property
    def avg_latency_ms(self) -> float:
        return self.latency_sum_ms / max(self.total, 1)

    @property
    def has_enough_data(self) -> bool:
        return self.total >= MIN_SAMPLES_FOR_ADJUSTMENT


@dataclass
class RoutingWeights:
    """
    Shift weights: how much traffic to move from one tier to the next.
    Positive = shift traffic UP (cheap->mid, mid->high).
    Values 0.0–1.0 represent the fraction of traffic to shift.
    """
    cheap_to_mid: float = 0.0      # e.g., 0.30 = 30% of cheap traffic goes to mid
    mid_to_high: float = 0.0
    high_to_mid_fallback: float = 0.0  # downshift if high tier is failing

    def should_upgrade(self, current_tier: str) -> Optional[str]:
        """
        Given the currently selected tier, return the upgraded tier
        if the shift weight exceeds a random threshold (probabilistic).
        Returns None if no upgrade needed.
        """
        import random
        if current_tier == "cheap" and random.random() < self.cheap_to_mid:
            return "mid"
        if current_tier == "mid" and random.random() < self.mid_to_high:
            return "high"
        if current_tier == "high" and random.random() < self.high_to_mid_fallback:
            return "mid"
        return None


class AdaptiveRouter:
    """
    Feedback-loop layer on top of the static ModelRouter.

    Usage:
        adaptive = get_adaptive_router()

        # 1. Get initial routing decision from static router
        from services.model_router import get_model_router
        decision = get_model_router().route(raw_input, mode)

        # 2. Apply adaptive adjustment
        adjusted_tier, _trace = await adaptive.adjust_tier(decision.tier)
        if adjusted_tier != decision.tier:
            decision = get_model_router().route(raw_input, mode, force_tier=adjusted_tier)

        # 3. After LLM call, record outcome
        await adaptive.record_outcome(
            tier=decision.tier,
            outcome="success",  # or "retry" or "fail"
            latency_ms=450,
        )
    """

    # v2.4.0 FIX-3B: Dampening constants
    _RECOMPUTE_COOLDOWN = 300.0    # 5 minutes between recomputes
    _MIN_WEIGHT_DELTA = 0.05       # ignore changes smaller than 5%

    # v2.5.0: Bounded influence + confidence + stickiness
    _CONFIDENCE_THRESHOLD = float(os.getenv("ADAPTIVE_CONFIDENCE_THRESHOLD", "0.60"))
    _STICKINESS_SECONDS = float(os.getenv("ADAPTIVE_STICKINESS_SECONDS", "60"))
    _TIER_ORDER = ["cheap", "mid", "high"]  # ordinal for ±1 bound

    def __init__(self):
        self._cached_weights: Optional[RoutingWeights] = None
        self._weights_fetched_at: float = 0.0
        self._weights_cache_ttl: float = 30.0  # local cache: 30s
        self._last_recompute_at: float = 0.0   # v2.4.0: cooldown tracker
        # v2.5.0: Stickiness -- last decision per tier
        self._sticky_decisions: dict[str, tuple[str, float]] = {}  # tier -> (decision, timestamp)

    async def adjust_tier(
        self,
        current_tier: str,
        *,
        task_complexity: str = "intermediate",
        budget_usage_pct: float = 0.0,
        confidence_override: float | None = None,
    ) -> tuple[str, dict]:
        """
        v2.5.0 -- Maybe shift the tier based on live metrics.

        Returns (adjusted_tier, decision_trace).

        Constraints:
        A. Bounded influence: max ±1 tier shift
        B. Confidence gating: ignore router if confidence < threshold
        C. Stickiness: hold decision for N seconds to prevent oscillation
        D. Budget-aware: only allow downgrade for low-complexity when budget > 90%
        """
        decision_trace = {
            "router_applied": False,
            "original_tier": current_tier,
            "adjusted_tier": current_tier,
            "reason": "none",
            "confidence": 0.0,
            "budget_usage_pct": budget_usage_pct,
            "task_complexity": task_complexity,
            "stickiness_active": False,
        }

        # v2.5.0 Step C: Stickiness -- return cached decision if within window
        sticky = self._sticky_decisions.get(current_tier)
        if sticky:
            cached_tier, cached_at = sticky
            if (time.monotonic() - cached_at) < self._STICKINESS_SECONDS:
                decision_trace["adjusted_tier"] = cached_tier
                decision_trace["stickiness_active"] = True
                if cached_tier != current_tier:
                    decision_trace["router_applied"] = True
                    decision_trace["reason"] = "stickiness"
                return cached_tier, decision_trace

        # ── Degraded mode: freeze routing at current tier ──────────
        if get_degradation_manager().is_degraded:
            decision_trace["reason"] = "degraded_mode_frozen"
            decision_trace["stickiness_active"] = False
            return current_tier, decision_trace

        weights = await self._get_weights()
        router_confidence = self._compute_confidence(weights)
        decision_trace["confidence"] = round(router_confidence, 3)

        # v2.5.0 Step B: Confidence gating
        effective_threshold = confidence_override if confidence_override is not None else self._CONFIDENCE_THRESHOLD
        if router_confidence < effective_threshold:
            decision_trace["reason"] = "low_confidence"
            self._sticky_decisions[current_tier] = (current_tier, time.monotonic())
            return current_tier, decision_trace

        # Compute raw shift
        upgraded = weights.should_upgrade(current_tier)
        if not upgraded or upgraded == current_tier:
            decision_trace["reason"] = "no_shift_needed"
            self._sticky_decisions[current_tier] = (current_tier, time.monotonic())
            return current_tier, decision_trace

        # v2.5.0 Step A: Bounded influence -- max ±1 tier
        bounded = self._bound_shift(current_tier, upgraded)

        # v2.5.0 Step E: Budget-aware routing
        if self._is_downgrade(current_tier, bounded):
            if budget_usage_pct > 0.90:
                complexity_level = {"basic": 1, "intermediate": 2, "advanced": 3, "expert": 4}.get(task_complexity, 2)
                if complexity_level > 1:
                    # Refuse downgrade for complex tasks near budget limit
                    decision_trace["reason"] = "budget_block_high_complexity"
                    self._sticky_decisions[current_tier] = (current_tier, time.monotonic())
                    return current_tier, decision_trace
                else:
                    decision_trace["reason"] = "budget_downgrade_low_complexity"
            else:
                decision_trace["reason"] = "latency" if bounded != current_tier else "none"
        else:
            # Determine reason for upgrade
            if weights.cheap_to_mid > 0 or weights.mid_to_high > 0:
                decision_trace["reason"] = "latency"
            else:
                decision_trace["reason"] = "fallback"

        decision_trace["router_applied"] = bounded != current_tier
        decision_trace["adjusted_tier"] = bounded

        if bounded != current_tier:
            logger.info(
                "Adaptive routing: %s -> %s (confidence=%.2f reason=%s weights: c->m=%.2f m->h=%.2f h->m=%.2f)",
                current_tier, bounded, router_confidence, decision_trace["reason"],
                weights.cheap_to_mid, weights.mid_to_high, weights.high_to_mid_fallback,
            )

        # Cache this decision for stickiness
        self._sticky_decisions[current_tier] = (bounded, time.monotonic())

        return bounded, decision_trace

    def _bound_shift(self, current: str, target: str) -> str:
        """v2.5.0: Enforce max ±1 tier shift."""
        try:
            curr_idx = self._TIER_ORDER.index(current)
            tgt_idx = self._TIER_ORDER.index(target)
        except ValueError:
            return current
        # Clamp to ±1
        clamped_idx = max(curr_idx - 1, min(curr_idx + 1, tgt_idx))
        return self._TIER_ORDER[clamped_idx]

    def _is_downgrade(self, current: str, target: str) -> bool:
        """Return True if target is a lower tier than current."""
        try:
            return self._TIER_ORDER.index(target) < self._TIER_ORDER.index(current)
        except ValueError:
            return False

    def _compute_confidence(self, weights: RoutingWeights) -> float:
        """
        v2.5.0: Confidence score for the routing decision (0.0–1.0).
        Based on magnitude of shift weights and data sufficiency.
        Higher shift = higher confidence that a change is needed.
        """
        max_shift = max(weights.cheap_to_mid, weights.mid_to_high, weights.high_to_mid_fallback)
        if max_shift <= 0:
            return 0.0
        # Confidence scales with shift magnitude, capped at 1.0
        return min(1.0, max_shift / 0.30)  # 30% shift = full confidence

    async def record_outcome(
        self,
        tier: str,
        outcome: str,       # "success" | "fail" | "retry"
        latency_ms: int = 0,
        user_negative: bool = False,
    ) -> None:
        """Record the outcome of an LLM call for adaptive weight calculation."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not wrapper.health.is_available:
            return  # silently skip when Redis is down

        # Time-windowed key: rolls over every METRICS_WINDOW_SEC
        window_id = int(time.time()) // METRICS_WINDOW_SEC
        key = f"adaptive_routing:metrics:{tier}:{window_id}"

        effective_outcome = outcome
        if user_negative and outcome == "success":
            effective_outcome = "retry"  # treat negative feedback as quality failure

        await wrapper.execute_lua(
            _RECORD_METRICS_LUA,
            1,
            key, effective_outcome, str(int(latency_ms)), str(METRICS_WINDOW_SEC + 60),
            timeout=0.15,
            label="adaptive_record",
        )

        # Recompute weights periodically (not on every call -- amortized)
        import random
        if random.random() < 0.05:   # 5% chance per call: ~1 recompute per 20 calls
            await self._recompute_weights()

    async def record_user_feedback(self, tier: str, positive: bool) -> None:
        """
        Record explicit user feedback (thumbs up/down).
        Negative feedback is weighted as 3x a retry for routing purposes.
        """
        if not positive:
            # Record as 3 retries to amplify the signal
            for _ in range(3):
                await self.record_outcome(tier, "retry", latency_ms=0)
        else:
            await self.record_outcome(tier, "success", latency_ms=0)

    async def get_metrics(self) -> dict:
        """Return current metrics and weights for observability."""
        metrics = {}
        for tier in ("cheap", "mid", "high"):
            m = await self._fetch_tier_metrics(tier)
            metrics[tier] = {
                "total": m.total,
                "success_rate": round(m.success_rate, 3),
                "retry_rate": round(m.retry_rate, 3),
                "fail_rate": round(m.fail_rate, 3),
                "avg_latency_ms": round(m.avg_latency_ms, 1),
            }
        weights = await self._get_weights()
        return {
            "metrics": metrics,
            "weights": {
                "cheap_to_mid": weights.cheap_to_mid,
                "mid_to_high": weights.mid_to_high,
                "high_to_mid_fallback": weights.high_to_mid_fallback,
            },
        }

    # ── Private ────────────────────────────────────────────────

    async def _get_weights(self) -> RoutingWeights:
        """Get cached weights, refreshing from Redis if stale."""
        now = time.monotonic()
        if self._cached_weights and (now - self._weights_fetched_at) < self._weights_cache_ttl:
            return self._cached_weights

        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not wrapper.health.is_available:
            return RoutingWeights()  # no shift when offline

        data = await wrapper.execute(
            lambda r: r.hgetall("adaptive_routing:weights"),
            fallback_value={},
            label="adaptive_get_weights",
        )

        weights = RoutingWeights(
            cheap_to_mid=float(data.get("cheap_to_mid", 0)),
            mid_to_high=float(data.get("mid_to_high", 0)),
            high_to_mid_fallback=float(data.get("high_to_mid_fallback", 0)),
        )
        self._cached_weights = weights
        self._weights_fetched_at = now
        return weights

    async def _recompute_weights(self) -> None:
        """
        Analyze metrics across all tiers and update routing weights.

        v2.4.0 FIX-3B: Added dampening and cooldown to prevent cascading oscillation.

        Rules:
        - If cheap retry_rate > 15%: shift 30% of cheap -> mid
        - If high retry_rate > 10%: shift 30% of high -> mid (fallback)
        - If mid retry_rate > 15% and high is healthy: shift 20% mid -> high
        - All shifts are capped at 0.50 (never shift more than 50%)
        - v2.4.0: Cooldown prevents recompute more than once every 5 minutes
        - v2.4.0: Delta filter ignores changes smaller than 5%
        - v2.4.0: Target tier health check before shifting traffic
        """
        # v2.4.0: Cooldown -- prevent oscillation under rapid failure bursts
        now = time.monotonic()
        if now - self._last_recompute_at < self._RECOMPUTE_COOLDOWN:
            return  # too soon, skip this recompute
        self._last_recompute_at = now

        cheap_m = await self._fetch_tier_metrics("cheap")
        mid_m = await self._fetch_tier_metrics("mid")
        high_m = await self._fetch_tier_metrics("high")

        weights = RoutingWeights()

        # v2.4.0: Check target tier health before shifting traffic to it
        if cheap_m.has_enough_data and cheap_m.retry_rate > SHIFT_CHEAP_RETRY_THRESHOLD:
            # Only shift cheap->mid if mid tier is actually healthy
            if not mid_m.has_enough_data or mid_m.retry_rate < SHIFT_CHEAP_RETRY_THRESHOLD:
                weights.cheap_to_mid = min(0.50, SHIFT_AMOUNT * (cheap_m.retry_rate / SHIFT_CHEAP_RETRY_THRESHOLD))
            else:
                logger.warning("Adaptive: cheap tier degraded but mid also unhealthy -- not shifting")

        if mid_m.has_enough_data and mid_m.retry_rate > SHIFT_CHEAP_RETRY_THRESHOLD:
            if high_m.has_enough_data and high_m.success_rate > 0.85:
                weights.mid_to_high = min(0.50, 0.20 * (mid_m.retry_rate / SHIFT_CHEAP_RETRY_THRESHOLD))

        if high_m.has_enough_data and high_m.retry_rate > SHIFT_HIGH_RETRY_THRESHOLD:
            # Only shift high->mid if mid tier is healthy
            if not mid_m.has_enough_data or mid_m.retry_rate < SHIFT_CHEAP_RETRY_THRESHOLD:
                weights.high_to_mid_fallback = min(0.50, SHIFT_AMOUNT * (high_m.retry_rate / SHIFT_HIGH_RETRY_THRESHOLD))
            else:
                logger.warning("Adaptive: high tier degraded but mid also unhealthy -- not shifting")

        # v2.4.0: Delta filter -- don't persist trivial changes that cause churn
        if self._cached_weights:
            delta_c2m = abs(weights.cheap_to_mid - self._cached_weights.cheap_to_mid)
            delta_m2h = abs(weights.mid_to_high - self._cached_weights.mid_to_high)
            delta_h2m = abs(weights.high_to_mid_fallback - self._cached_weights.high_to_mid_fallback)
            if max(delta_c2m, delta_m2h, delta_h2m) < self._MIN_WEIGHT_DELTA:
                logger.debug("Adaptive: weight delta below threshold (%.3f) -- skipping update",
                             max(delta_c2m, delta_m2h, delta_h2m))
                return  # dampen noise-level fluctuations

        # ── Stability rate limiter: block excessive routing shifts ───
        limiter = get_stability_limiter()
        allowed, lim_reason = await limiter.check_and_record(ChangeCategory.ROUTING_SHIFT)
        if not allowed:
            logger.info(
                "Adaptive: routing weight update blocked by stability limiter: %s",
                lim_reason,
            )
            return

        # Persist weights to Redis
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if wrapper.health.is_available:
            await wrapper.execute(
                lambda r: r.hset("adaptive_routing:weights", mapping={
                    "cheap_to_mid": str(round(weights.cheap_to_mid, 3)),
                    "mid_to_high": str(round(weights.mid_to_high, 3)),
                    "high_to_mid_fallback": str(round(weights.high_to_mid_fallback, 3)),
                    "updated_at": str(int(time.time())),
                }),
                label="adaptive_set_weights",
            )
            await wrapper.execute(
                lambda r: r.expire("adaptive_routing:weights", WEIGHTS_TTL),
                label="adaptive_weights_ttl",
            )

        self._cached_weights = weights
        self._weights_fetched_at = time.monotonic()
        logger.info(
            "Adaptive weights recomputed: cheap->mid=%.2f mid->high=%.2f high->mid=%.2f",
            weights.cheap_to_mid, weights.mid_to_high, weights.high_to_mid_fallback,
        )

    async def _fetch_tier_metrics(self, tier: str) -> TierMetrics:
        """Fetch metrics for the current time window."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not wrapper.health.is_available:
            return TierMetrics()

        window_id = int(time.time()) // METRICS_WINDOW_SEC
        key = f"adaptive_routing:metrics:{tier}:{window_id}"

        data = await wrapper.execute(
            lambda r: r.hgetall(key),
            fallback_value={},
            label="adaptive_fetch_metrics",
        )

        if not data:
            return TierMetrics()

        return TierMetrics(
            total=int(data.get("count", 0)),
            success=int(data.get("success", 0)),
            fail=int(data.get("fail", 0)),
            retry=int(data.get("retry", 0)),
            latency_sum_ms=int(data.get("latency_sum", 0)),
        )


# ── Singleton ──────────────────────────────────────────────────
_adaptive: Optional[AdaptiveRouter] = None


def get_adaptive_router() -> AdaptiveRouter:
    global _adaptive
    if _adaptive is None:
        _adaptive = AdaptiveRouter()
    return _adaptive
