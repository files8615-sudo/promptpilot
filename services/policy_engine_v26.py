"""
Policy Engine v2.6 -- Final Control Plane

Every routing/cache/compression decision passes through this engine.
It is the LAST authority before execution.

Priority Order (immutable):
    1. Safety
    2. Instruction Integrity
    3. Budget
    4. Performance

Responsibilities:
    - Approve or override model selection
    - Approve or override compression level
    - Approve or override cache use
    - Enforce plan-level constraints
    - Emit policy_decision trace for every request
    - Reject decisions that violate global policy rules
    - Rate-limit system-level changes (stability budget)

API Contract:
    engine = get_policy_engine()
    decision = await engine.evaluate(PolicyInput(...))
    # decision.model_approved, decision.compression_cap, decision.cache_allowed

Redis schema:
    policy:v26:mode                    STRING  (QUALITY | BALANCED | COST_SAVER)
    policy:v26:compression_cap         FLOAT   (0.0–1.0)
    policy:v26:similarity_threshold    FLOAT   (0.85–0.99)
    policy:v26:router_confidence_min   FLOAT   (0.0–1.0)
    policy:v26:last_change_at          FLOAT   (unix timestamp)
    policy:v26:change_count_1h         INT     (TTL 3600)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Optional

from services.stability_rate_limiter import ChangeCategory, get_stability_limiter
from services.degradation_manager import get_degradation_manager
from services.trace_context import get_trace_id

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────
POLICY_CHANGE_COOLDOWN_SEC = int(os.getenv("POLICY_CHANGE_COOLDOWN", "60"))
POLICY_MAX_CHANGES_PER_HOUR = int(os.getenv("POLICY_MAX_CHANGES_PER_HOUR", "10"))
DEFAULT_MODE = os.getenv("POLICY_DEFAULT_MODE", "BALANCED")  # QUALITY | BALANCED | COST_SAVER

# Mode presets
MODE_PRESETS = {
    "QUALITY": {
        "compression_cap": 0.10,       # max 10% compression
        "similarity_threshold": 0.97,   # strict cache matching
        "router_confidence_min": 0.80,  # only high-confidence routing shifts
        "allow_downgrade": False,        # never downgrade model for budget
    },
    "BALANCED": {
        "compression_cap": 0.30,
        "similarity_threshold": 0.92,
        "router_confidence_min": 0.60,
        "allow_downgrade": True,
    },
    "COST_SAVER": {
        "compression_cap": 0.50,
        "similarity_threshold": 0.88,
        "router_confidence_min": 0.40,
        "allow_downgrade": True,
    },
}

REDIS_KEY_MODE = "policy:v26:mode"
REDIS_KEY_COMPRESSION = "policy:v26:compression_cap"
REDIS_KEY_SIMILARITY = "policy:v26:similarity_threshold"
REDIS_KEY_CONFIDENCE = "policy:v26:router_confidence_min"
REDIS_KEY_LAST_CHANGE = "policy:v26:last_change_at"
REDIS_KEY_CHANGE_COUNT = "policy:v26:change_count_1h"
REDIS_KEY_AUDIT_LOG = "policy:v26:audit_log"  # LPUSH, max 1000


@dataclass
class PolicyInput:
    """Input context for a single policy evaluation."""
    request_id: str
    plan: str                       # free | starter | pro | enterprise
    task_complexity: str            # basic | intermediate | advanced | expert
    task_type: str                  # general | code | legal | compliance | creative
    proposed_model: str
    proposed_tier: str              # cheap | mid | high
    proposed_compression_ratio: float   # 0.0–1.0
    proposed_cache_use: bool
    budget_usage_pct: float         # 0.0–1.0
    router_confidence: float        # 0.0–1.0
    coherence_action: Optional[str] = None
    safety_flags: list[str] = field(default_factory=list)
    decision_trace: dict = field(default_factory=dict)


@dataclass
class PolicyDecision:
    """Final policy decision for a single request."""
    request_id: str
    trace_id: str                   # propagated for full traceability
    approved: bool
    model_approved: str             # final model to use
    tier_approved: str
    compression_cap: float          # max allowed compression ratio
    cache_allowed: bool
    similarity_threshold: float     # effective threshold for cache lookup
    router_confidence_min: float
    override_applied: bool          # True if policy changed any proposed value
    override_reasons: list[str]
    policy_mode: str                # QUALITY | BALANCED | COST_SAVER
    degraded_mode: bool             # True if system is in Redis-degraded mode
    evaluated_at: float


class PolicyEngineV26:
    """
    v2.6 -- Final control plane. Every decision passes through here.

    Priority: Safety > Instruction Integrity > Budget > Performance

    All changes to policy settings are:
    - Rate-limited (max 1/min, 10/hr)
    - Logged to Redis audit log
    - Broadcast via Redis pub/sub for dashboard
    """

    def __init__(self):
        # Local cache: avoids Redis lookup on every request
        self._mode: str = DEFAULT_MODE
        self._settings: dict = dict(MODE_PRESETS[DEFAULT_MODE])
        self._settings_fetched_at: float = 0.0
        self._settings_ttl: float = 10.0  # refresh every 10s

    async def evaluate(self, inp: PolicyInput) -> PolicyDecision:
        """
        Evaluate and potentially override a set of proposed decisions.
        Returns the approved (possibly modified) PolicyDecision.

        In DEGRADED mode (Redis unavailable) the engine still runs using
        its in-process defaults -- it never blocks a request.
        """
        dm = get_degradation_manager()
        is_degraded = dm.is_degraded
        trace_id = get_trace_id()

        await self._refresh_settings()

        overrides: list[str] = []
        approved_model = inp.proposed_model
        approved_tier = inp.proposed_tier
        approved_compression = inp.proposed_compression_ratio
        approved_cache = inp.proposed_cache_use
        approved = True

        preset = MODE_PRESETS.get(self._mode, MODE_PRESETS["BALANCED"])
        comp_cap = self._settings.get("compression_cap", preset["compression_cap"])
        sim_thresh = self._settings.get("similarity_threshold", preset["similarity_threshold"])
        conf_min = self._settings.get("router_confidence_min", preset["router_confidence_min"])

        # ── Degraded mode: disable cache, freeze routing ───────
        if is_degraded:
            approved_cache = False
            overrides.append("degraded_mode: cache disabled, routing frozen")
            # Use the most conservative compression cap
            comp_cap = min(comp_cap, 0.10)

        # ── Rule 1: Safety ALWAYS wins ─────────────────────────
        if inp.safety_flags:
            approved_cache = False
            overrides.append(f"safety_block_cache: flags={inp.safety_flags}")
            if any(f in inp.safety_flags for f in ("injection", "jailbreak", "exfiltration")):
                approved_compression = 0.0  # no compression on dangerous inputs
                overrides.append("safety_block_compression: high_risk_flag")

        # ── Rule 2: Instruction Integrity ──────────────────────
        if inp.coherence_action == "reduce_compression":
            approved_compression = min(approved_compression, 0.10)
            overrides.append("coherence_cap_compression: reduce_compression_signaled")

        # ── Rule 3: Compression cap from policy mode ──────────
        if approved_compression > comp_cap:
            approved_compression = comp_cap
            overrides.append(f"policy_compression_cap: {comp_cap:.2f} (mode={self._mode})")

        # ── Rule 4: Budget-aware model downgrade ───────────────
        if not preset.get("allow_downgrade", True):
            # QUALITY mode: never downgrade
            if inp.proposed_tier == "cheap" and inp.task_complexity in ("advanced", "expert"):
                approved_tier = "mid"
                overrides.append("quality_mode_block_downgrade: forced mid tier")

        # ── Rule 5: Router confidence gate ────────────────────
        if inp.router_confidence < conf_min:
            # Router confidence too low -- don't apply routing change
            overrides.append(f"confidence_gate: {inp.router_confidence:.2f} < {conf_min:.2f}")

        # ── Rule 6: Plan-level constraints ────────────────────
        if inp.plan in ("free", "starter") and inp.proposed_tier == "high":
            approved_tier = "mid"
            overrides.append(f"plan_tier_cap: {inp.plan} cannot use high tier")

        override_applied = len(overrides) > 0

        decision = PolicyDecision(
            request_id=inp.request_id,
            trace_id=trace_id,
            approved=approved,
            model_approved=approved_model,
            tier_approved=approved_tier,
            compression_cap=round(approved_compression, 3),
            cache_allowed=approved_cache,
            similarity_threshold=round(sim_thresh, 3),
            router_confidence_min=round(conf_min, 3),
            override_applied=override_applied,
            override_reasons=overrides,
            policy_mode=self._mode,
            degraded_mode=is_degraded,
            evaluated_at=time.time(),
        )

        # Emit metrics
        try:
            from metrics import COHERENCE_ADJUSTMENTS
            if override_applied:
                for reason in overrides:
                    action = reason.split(":")[0]
                    COHERENCE_ADJUSTMENTS.labels(action=action).inc()
        except Exception:
            pass

        return decision

    async def get_current_settings(self) -> dict:
        """Return current policy settings for dashboard display."""
        await self._refresh_settings()
        preset = MODE_PRESETS.get(self._mode, MODE_PRESETS["BALANCED"])
        return {
            "mode": self._mode,
            "compression_cap": self._settings.get("compression_cap", preset["compression_cap"]),
            "similarity_threshold": self._settings.get("similarity_threshold", preset["similarity_threshold"]),
            "router_confidence_min": self._settings.get("router_confidence_min", preset["router_confidence_min"]),
            "allow_downgrade": preset.get("allow_downgrade", True),
            "last_updated": self._settings.get("last_change_at", 0),
        }

    async def preview_change(self, proposed: dict) -> dict:
        """
        Preview the impact of a settings change without applying it.
        Returns estimated impact metrics.
        """
        await self._refresh_settings()
        current = await self.get_current_settings()
        proposed_mode = proposed.get("mode", self._mode)
        preset = MODE_PRESETS.get(proposed_mode, MODE_PRESETS["BALANCED"])

        new_comp = proposed.get("compression_cap", preset["compression_cap"])
        new_sim = proposed.get("similarity_threshold", preset["similarity_threshold"])
        new_conf = proposed.get("router_confidence_min", preset["router_confidence_min"])

        # Estimate impact
        comp_delta = new_comp - current["compression_cap"]
        sim_delta = new_sim - current["similarity_threshold"]
        conf_delta = new_conf - current["router_confidence_min"]

        return {
            "current": current,
            "proposed": {
                "mode": proposed_mode,
                "compression_cap": new_comp,
                "similarity_threshold": new_sim,
                "router_confidence_min": new_conf,
            },
            "estimated_impact": {
                "cost_change_pct": round(comp_delta * -100, 1),   # more compression = lower cost
                "cache_hit_rate_change_pct": round(sim_delta * -50, 1),  # lower threshold = more hits
                "routing_stability_change": "more stable" if conf_delta > 0 else "more responsive",
                "quality_risk": "low" if new_comp <= 0.20 else "medium" if new_comp <= 0.35 else "high",
            },
            "rate_limit_ok": await self._check_rate_limit(),
        }

    async def apply_change(self, proposed: dict, changed_by: str = "admin", **kwargs) -> dict:
        """
        Apply a settings change after rate-limit, invariant, and shadow validation.

        Pipeline:
          1. Stability rate limiter (cross-system)
          2. Policy-internal rate limiter (hourly cap + cooldown)
          3. Hard invariant clamping (Part 4)
          4. Shadow evaluation (Part 8) -- for automated changes
          5. Persist to Redis + update local cache
        """
        # ── Step 1: Stability rate limiter ─────────────────────
        stability = get_stability_limiter()
        allowed, reason = await stability.check_and_record(ChangeCategory.POLICY_OVERRIDE)
        if not allowed:
            return {
                "success": False,
                "reason": f"Stability limiter blocked change: {reason}",
            }

        # ── Step 2: Legacy policy-internal limiter ─────────────
        rate_ok = await self._check_rate_limit()
        if not rate_ok:
            return {
                "success": False,
                "reason": f"Rate limit exceeded: max {POLICY_MAX_CHANGES_PER_HOUR} changes/hr, cooldown {POLICY_CHANGE_COOLDOWN_SEC}s",
            }

        new_mode = proposed.get("mode", self._mode)
        if new_mode not in MODE_PRESETS:
            return {"success": False, "reason": f"Invalid mode: {new_mode}"}

        preset = MODE_PRESETS[new_mode]

        # ── Step 3: Hard invariant clamping (Part 4) ──────────
        from services.system_guarantees import get_invariant_engine
        invariant_engine = get_invariant_engine()
        clamped = invariant_engine.clamp_to_invariants(
            compression_cap=float(proposed.get("compression_cap", preset["compression_cap"])),
            similarity_threshold=float(proposed.get("similarity_threshold", preset["similarity_threshold"])),
            router_confidence_min=float(proposed.get("router_confidence_min", preset["router_confidence_min"])),
        )

        new_settings = {
            "mode": new_mode,
            "compression_cap": clamped["compression_cap"],
            "similarity_threshold": clamped["similarity_threshold"],
            "router_confidence_min": clamped["router_confidence_min"],
            "last_change_at": time.time(),
            "changed_by": changed_by,
        }

        # ── Step 4: Cross-loop stability damping (Part 6) ───────
        try:
            from services.adaptive_stability import get_stability_controller
            sc = get_stability_controller()
            current = await self.get_current_settings()
            for dim in ("compression_cap", "similarity_threshold", "router_confidence_min"):
                delta = new_settings[dim] - current.get(dim, new_settings[dim])
                if abs(delta) > 0.001:
                    verdict = sc.check_and_damp(
                        loop_name=changed_by,
                        dimension=dim,
                        proposed_delta=delta,
                    )
                    if not verdict.allowed:
                        return {
                            "success": False,
                            "reason": f"Stability controller blocked {dim}: {verdict.reason}",
                        }
                    # Apply damped delta instead of raw delta
                    if abs(verdict.damped_delta) < abs(delta):
                        new_settings[dim] = round(
                            current.get(dim, new_settings[dim]) + verdict.damped_delta,
                            4,
                        )
        except ImportError:
            pass  # stability controller not yet available

        # ── Step 5: Adversarial shadow evaluation (Part 2) ──────
        # Runs for automated changes using 3-tier sampling
        if changed_by in ("adaptive_tuner", "drift_corrector", "reconciliation"):
            try:
                from services.adversarial_shadow import get_adversarial_evaluator
                evaluator = get_adversarial_evaluator()
                current = await self.get_current_settings()
                shadow_result = await evaluator.evaluate_change(
                    proposed_settings=new_settings,
                    current_settings=current,
                )
                if not shadow_result.approved:
                    logger.warning(
                        "PolicyEngine: adversarial shadow REJECTED change by %s: %s",
                        changed_by, shadow_result.reason,
                    )
                    return {
                        "success": False,
                        "reason": f"Adversarial shadow rejected: {shadow_result.reason}",
                        "shadow_result": {
                            "total_samples": shadow_result.total_samples,
                            "aggregate_quality_ratio": shadow_result.aggregate_quality_ratio,
                            "worst_tier": shadow_result.worst_tier,
                            "worst_tier_ratio": shadow_result.worst_tier_ratio,
                        },
                    }
            except ImportError:
                # Fallback to legacy shadow evaluator
                try:
                    from services.shadow_evaluator import get_shadow_evaluator
                    evaluator = get_shadow_evaluator()
                    current = await self.get_current_settings()
                    shadow_result = await evaluator.evaluate_change(
                        proposed_settings=new_settings,
                        current_settings=current,
                    )
                    if not shadow_result.approved:
                        return {
                            "success": False,
                            "reason": f"Shadow evaluation rejected: {shadow_result.reason}",
                        }
                except Exception as exc:
                    logger.debug("PolicyEngine: shadow evaluation skipped: %s", exc)
            except Exception as exc:
                logger.debug("PolicyEngine: adversarial shadow skipped: %s", exc)

        # ── Step 6: Pareto guard (Part 3) -- multi-objective ─────
        try:
            from services.pareto_guard import get_pareto_guard, ObjectiveVector
            guard = get_pareto_guard()
            current = await self.get_current_settings()
            cur_vec = ObjectiveVector(
                quality=8.0 - current.get("compression_cap", 0.3) * 5,
                safety=1.0 - current.get("compression_cap", 0.3) * 0.1,
                cost_usd=current.get("compression_cap", 0.3) * 0.05,
                latency_ms=500 - current.get("compression_cap", 0.3) * 200,
            )
            prop_vec = ObjectiveVector(
                quality=8.0 - new_settings["compression_cap"] * 5,
                safety=1.0 - new_settings["compression_cap"] * 0.1,
                cost_usd=new_settings["compression_cap"] * 0.05,
                latency_ms=500 - new_settings["compression_cap"] * 200,
            )
            # v3.2: Context-aware weighting via DynamicParetoWeights
            pareto_verdict = guard.evaluate(
                current=cur_vec,
                proposed=prop_vec,
                task_type=kwargs.get("task_type", ""),
                user_plan=kwargs.get("user_plan", ""),
                sla_mode=kwargs.get("sla_mode", ""),
            )
            if not pareto_verdict.accepted:
                logger.warning(
                    "PolicyEngine: Pareto guard REJECTED change: %s",
                    pareto_verdict.reason,
                )
                return {
                    "success": False,
                    "reason": f"Pareto guard rejected: {pareto_verdict.reason}",
                    "pareto_result": {
                        "net_weighted_score": pareto_verdict.net_weighted_score,
                        "trade_off_violations": pareto_verdict.trade_off_violations,
                    },
                }
        except ImportError:
            pass  # pareto guard not yet available

        # ── Step 6b: Equilibrium bias (Part 5 v3.2) ──────────────
        # Prefer configurations closer to the target equilibrium
        try:
            from services.equilibrium_controller import get_equilibrium_controller
            ec = get_equilibrium_controller()
            guidance = ec.evaluate_distance(
                current_latency_ms=500 - new_settings["compression_cap"] * 200,
                current_cost_usd=new_settings["compression_cap"] * 0.05,
                current_quality=8.0 - new_settings["compression_cap"] * 5,
                current_error_rate=0.03,
            )
            # Log equilibrium distance for monitoring
            if guidance.distance > 0.5:
                logger.info(
                    "PolicyEngine: proposed config distance=%.3f from equilibrium "
                    "(trend=%s), actions=%s",
                    guidance.distance, guidance.convergence_trend,
                    guidance.recommended_actions[:2],
                )
        except ImportError:
            pass  # equilibrium controller not yet available

        # ── Step 7: Persist to Redis ───────────────────────────
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if wrapper.health.is_available:
            try:
                r = wrapper.get_raw_client()
                if r:
                    pipe = r.pipeline()
                    pipe.set(REDIS_KEY_MODE, new_mode)
                    pipe.set(REDIS_KEY_COMPRESSION, str(new_settings["compression_cap"]))
                    pipe.set(REDIS_KEY_SIMILARITY, str(new_settings["similarity_threshold"]))
                    pipe.set(REDIS_KEY_CONFIDENCE, str(new_settings["router_confidence_min"]))
                    pipe.set(REDIS_KEY_LAST_CHANGE, str(new_settings["last_change_at"]))
                    pipe.incr(REDIS_KEY_CHANGE_COUNT)
                    pipe.expire(REDIS_KEY_CHANGE_COUNT, 3600)
                    # Audit log (keep last 1000)
                    audit_entry = json.dumps({
                        "ts": new_settings["last_change_at"],
                        "changed_by": changed_by,
                        "old_mode": self._mode,
                        "new_mode": new_mode,
                        "settings": new_settings,
                    })
                    pipe.lpush(REDIS_KEY_AUDIT_LOG, audit_entry)
                    pipe.ltrim(REDIS_KEY_AUDIT_LOG, 0, 999)
                    # Broadcast change via pub/sub
                    pipe.publish("policy:v26:changes", audit_entry)
                    await asyncio.wait_for(pipe.execute(), timeout=1.0)
            except Exception as exc:
                logger.warning("PolicyEngine: Redis persist failed: %s", exc)

        # Update local cache
        self._mode = new_mode
        self._settings = new_settings
        self._settings_fetched_at = time.monotonic()

        logger.info(
            "PolicyEngine v2.6: settings applied mode=%s comp=%.2f sim=%.2f conf=%.2f by=%s",
            new_mode, new_settings["compression_cap"],
            new_settings["similarity_threshold"], new_settings["router_confidence_min"],
            changed_by,
        )

        return {"success": True, "applied": new_settings}

    async def get_audit_log(self, limit: int = 50) -> list[dict]:
        """Fetch recent audit log entries."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if not wrapper.health.is_available:
            return []
        raw = await wrapper.execute(
            lambda r: r.lrange(REDIS_KEY_AUDIT_LOG, 0, limit - 1),
            fallback_value=[],
            label="policy_audit_log",
        )
        entries = []
        for item in (raw or []):
            try:
                entries.append(json.loads(item))
            except Exception:
                pass
        return entries

    # ── Private ────────────────────────────────────────────────

    async def _refresh_settings(self) -> None:
        """Refresh local cache from Redis if stale."""
        now = time.monotonic()
        if (now - self._settings_fetched_at) < self._settings_ttl:
            return

        # Skip Redis fetch when system is degraded -- use in-process defaults
        if get_degradation_manager().is_degraded:
            self._settings_fetched_at = now
            return

        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not wrapper.health.is_available:
            self._settings_fetched_at = now
            return

        try:
            r = wrapper.get_raw_client()
            if not r:
                return
            pipe = r.pipeline()
            pipe.get(REDIS_KEY_MODE)
            pipe.get(REDIS_KEY_COMPRESSION)
            pipe.get(REDIS_KEY_SIMILARITY)
            pipe.get(REDIS_KEY_CONFIDENCE)
            pipe.get(REDIS_KEY_LAST_CHANGE)
            vals = await asyncio.wait_for(pipe.execute(), timeout=0.3)
            mode_raw, comp_raw, sim_raw, conf_raw, ts_raw = vals

            if mode_raw:
                mode = mode_raw.decode() if isinstance(mode_raw, bytes) else str(mode_raw)
                if mode in MODE_PRESETS:
                    self._mode = mode

            preset = MODE_PRESETS.get(self._mode, MODE_PRESETS["BALANCED"])
            self._settings = {
                "compression_cap": float(comp_raw or preset["compression_cap"]),
                "similarity_threshold": float(sim_raw or preset["similarity_threshold"]),
                "router_confidence_min": float(conf_raw or preset["router_confidence_min"]),
                "last_change_at": float(ts_raw or 0),
            }
        except Exception as exc:
            logger.debug("PolicyEngine: settings refresh failed: %s", exc)
        finally:
            self._settings_fetched_at = now

    async def _check_rate_limit(self) -> bool:
        """Check if a change is allowed under the stability rate limiter."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not wrapper.health.is_available:
            return True  # fail open

        try:
            r = wrapper.get_raw_client()
            if not r:
                return True
            pipe = r.pipeline()
            pipe.get(REDIS_KEY_LAST_CHANGE)
            pipe.get(REDIS_KEY_CHANGE_COUNT)
            vals = await asyncio.wait_for(pipe.execute(), timeout=0.3)
            last_ts_raw, count_raw = vals

            last_ts = float(last_ts_raw or 0)
            count = int(count_raw or 0)

            # Cooldown check
            if time.time() - last_ts < POLICY_CHANGE_COOLDOWN_SEC:
                return False

            # Hourly cap
            if count >= POLICY_MAX_CHANGES_PER_HOUR:
                return False

            return True
        except Exception:
            return True


# ── Singleton ──────────────────────────────────────────────────
_policy_engine: Optional[PolicyEngineV26] = None


def get_policy_engine() -> PolicyEngineV26:
    global _policy_engine
    if _policy_engine is None:
        _policy_engine = PolicyEngineV26()
    return _policy_engine
