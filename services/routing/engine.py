"""
AI Routing Economics Engine v2 — Core Decision Module

14-rule decision tree for margin-aware, latency-aware, risk-aware provider selection.
See services/routing/__init__.py for usage.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ── ENV configuration ──────────────────────────────────────────────────────
MARGIN_FLOOR_PCT           = float(os.getenv("ROUTING_MARGIN_FLOOR_PCT",   "40"))
LOW_BALANCE_THRESHOLD      = Decimal(os.getenv("ROUTING_LOW_BALANCE_THRESHOLD", "50"))
CRITICAL_BALANCE_THRESHOLD = Decimal(os.getenv("ROUTING_CRITICAL_BALANCE", "10"))
CACHE_HIT_FAST_PATH_PROB   = float(os.getenv("ROUTING_CACHE_FASTPATH",  "0.80"))
RISK_BLOCK_THRESHOLD       = float(os.getenv("ROUTING_RISK_BLOCK",      "0.80"))
RISK_DOWNGRADE_THRESHOLD   = float(os.getenv("ROUTING_RISK_DOWNGRADE",  "0.55"))
LATENCY_SLO_MS: Dict[str, float] = {"cheap": 800, "mid": 2000, "high": 4000}


# ── Input contract ─────────────────────────────────────────────────────────

@dataclass
class RoutingRequest:
    request_id:             str
    user_id:                str
    org_id:                 Optional[str]
    plan_code:              str
    raw_input:              str
    mode:                   str     = "auto"
    estimated_input_tokens: Optional[int] = None
    estimated_output_tokens: Optional[int] = None
    wallet_balance:         Decimal = Decimal("0")
    monthly_spend_usd:      float   = 0.0
    monthly_revenue_usd:    float   = 0.0
    ltv_score:              float   = 0.5
    retention_prob:         float   = 0.7
    risk_score:             float   = 0.0
    cache_probability:      float   = 0.0
    preferred_provider:     Optional[str] = None
    region:                 str     = "global"
    max_latency_ms:         Optional[float] = None
    force_tier:             Optional[str]   = None
    policy:                 Optional[str]   = None
    using_byok:             bool            = False

    # P11: Capability requirements — hard-filter providers missing these capabilities
    require_structured_output: bool = False   # JSON/schema compliance >= 0.85
    require_tool_calling:      bool = False   # function-calling >= 0.82
    require_long_context:      bool = False   # >64k context quality >= 0.85  (auto-set if tokens > 64000)
    require_code_edit:         bool = False   # code edit fidelity >= 0.85


# ── Output contract ────────────────────────────────────────────────────────

@dataclass
class RoutingDecisionV2:
    provider:               str
    model:                  str
    tier:                   str
    fallback_chain:         List[Dict]
    estimated_cost_usd:     float
    projected_margin_pct:   float
    cost_ceiling_usd:       float
    routing_reason:         str
    force_compression:      bool
    degraded:               bool
    risk_flags:             List[str]
    predicted_latency_p50_ms: float
    predicted_latency_p95_ms: float
    meets_latency_slo:      bool
    cost_snapshot_ts:       float
    per_1m_input_usd:       float
    per_1m_output_usd:      float
    request_id:             str
    user_id:                str
    routing_reason_str:     str = ""
    policy:                 Optional[str] = None
    max_output_tokens:      Optional[int] = None
    routing_confidence:     float = 1.0

    def __post_init__(self):
        self.routing_reason_str = self.routing_reason


# ── Engine ─────────────────────────────────────────────────────────────────

class AIRoutingEconomicsEngine:
    """
    Production-grade AI routing engine.
    Synchronous decide() < 1ms. Async execute_with_fallback() for live calls.
    """

    def decide(self, req: RoutingRequest) -> RoutingDecisionV2:
        from services.routing.provider_registry import get_registry
        from services.routing.dynamic_weighter import get_weighter
        from services.routing.cost_predictor import get_cost_predictor
        from services.model_router import get_model_router
        from services.plan_config import (
            get_model_constraints, normalize_plan, get_cost_ceilings
        )
        from services.routing.complexity_scorer import get_complexity_scorer
        from services.routing.tier_execution_caps import get_tier_execution_caps
        from services.routing.output_governor import get_output_governor
        from services.routing.tenant_economics import get_tenant_economics

        t0 = time.monotonic()
        plan = normalize_plan(req.plan_code)
        reasons: List[str] = []
        risk_flags: List[str] = []
        force_compression = False
        degraded = False
        eqs_prevented_escalation = False

        # ── Runtime Modes Mapping ───────────────────────────────────────────
        # Translates external developer runtime preferences to routing strategies
        mode = (req.mode or "balanced").lower().strip()
        if mode == "fast":
            req.force_tier = "cheap"
            reasons.append("RUNTIME_MODE:fast→cheap_only")
        elif mode == "cost_saver":
            req.cache_probability = max(req.cache_probability, 0.85)
            req.force_tier = "cheap"
            reasons.append("RUNTIME_MODE:cost_saver→aggressive_cache+cheap")
        elif mode == "enterprise_safe":
            req.preferred_provider = "anthropic"
            reasons.append("RUNTIME_MODE:enterprise_safe→anthropic_only")
        elif mode == "premium":
            # Escalation allowed, block low-tier overrides
            reasons.append("RUNTIME_MODE:premium→escalation_allowed")

        # Resolve active policy (coordinator emergency override takes precedence)
        from services.routing.policy_config import get_policy_engine
        policy_engine = get_policy_engine()
        policy_name = req.policy or policy_engine.resolve_policy_name(req.plan_code)

        # ── Coordinator: emergency policy override ────────────────────────
        try:
            from services.coordination.runtime_coordinator import get_runtime_coordinator
            _coordinator = get_runtime_coordinator()
            _emergency = _coordinator.get_emergency_override_sync()
            if _emergency:
                policy_name = _emergency
                reasons.append(f"COORD_OVERRIDE:{_emergency}")
        except Exception:
            pass

        system_state = "NORMAL"
        try:
            from services.coordination.runtime_state_machine import get_state_machine
            system_state = get_state_machine().current_state().value
        except Exception:
            pass

        policy = policy_engine.get_policy(policy_name)

        if not req.preferred_provider:
            req.preferred_provider = policy.preferred_provider

        # Rule 0 — Tenant Isolation Economics
        tenant_eco = get_tenant_economics()
        caps = get_tier_execution_caps()
        if req.org_id and not tenant_eco.is_org_within_limits_sync(req.org_id):
            req.force_tier = "cheap"
            reasons.append("TENANT_LIMIT_EXCEEDED→cheap")

        # ── Complexity Scoring Pipeline ──────────────────────────────────
        scorer = get_complexity_scorer()
        comp_score = scorer.classify(
            raw_input=req.raw_input,
            mode=req.mode,
            estimated_input_tokens=req.estimated_input_tokens,
            retry_count=0,
            cache_probability=req.cache_probability,
        )
        score = comp_score.score

        # ── P10: Prompt Intent Classification ──────────────────────────────
        # Classify the prompt intent for specialization routing.
        # This is fast (heuristic-only) and non-blocking.
        detected_intent = None
        try:
            from services.routing.prompt_intent import get_intent_classifier
            _intent_result = get_intent_classifier().classify(req.raw_input)
            detected_intent = _intent_result.intent.value
            reasons.append(f"INTENT:{detected_intent}(conf={_intent_result.confidence:.2f})")
        except Exception:
            pass  # non-fatal — routing continues without intent bias

        # Rule 1 — Critical balance
        if not req.using_byok and req.wallet_balance <= CRITICAL_BALANCE_THRESHOLD:
            tier = "cheap"
            force_compression = True
            reasons.append(f"EMERGENCY:balance={req.wallet_balance}")

        # Rule 2 — High risk score
        elif req.risk_score >= RISK_BLOCK_THRESHOLD:
            tier = "cheap"
            risk_flags.append(f"high_risk={req.risk_score:.2f}")
            reasons.append(f"RISK:score={req.risk_score:.2f}→cheap")

        # Rule 3 — Cache hit likely
        elif req.cache_probability >= 0.70:
            tier = "cheap"
            reasons.append(f"CACHE:p={req.cache_probability:.2f}")

        else:
            # Rule 4 — Complexity classification using ComplexityScorer
            tier = comp_score.recommended_tier
            reasons.append(comp_score.routing_reason)

            # Rule 4.2 — Outcome-Based Escalation (EQS Intelligence)
            # If the cheap/mid tier has historically produced low quality for this user's
            # request pattern, upgrade to the next tier proactively.
            # This check is intentionally placed BEFORE margin/plan guards so that
            # EQS-driven escalation is still subject to those constraints.
            try:
                from services.routing.runtime_evaluator import get_runtime_evaluator
                _evaluator = get_runtime_evaluator()
                # Only run EQS escalation check for non-forced tiers
                if not req.force_tier:
                    _advice = _evaluator.should_escalate(
                        provider=comp_score.recommended_tier,  # use tier as proxy key
                        model=comp_score.recommended_model,
                        retry_count=0,
                        session_id=req.request_id[:8],  # coarse session key
                        plan_code=plan,
                    )
                    if _advice.should_escalate:
                        _old_tier = tier
                        tier = _advice.recommended_tier or ("mid" if tier == "cheap" else "high")
                        reasons.append(
                            f"EQS_ESCALATION:eqs={_advice.current_eqs:.3f}"
                            f"→{_old_tier}→{tier}"
                            f" samples={_advice.sample_count}"
                        )
                        logger.debug(
                            "eqs_escalation request_id=%s %s→%s reason=%s",
                            req.request_id, _old_tier, tier, _advice.reason,
                        )
                    elif _advice.sample_count > 0:
                        # EQS checked historical data and explicitly decided NOT to escalate
                        eqs_prevented_escalation = True
            except Exception:
                pass  # non-fatal — continue with heuristic tier

            # Rule 4.5 — Monthly Margin Guard
            # If the organization's monthly margin is below 25%, downgrade high to mid, and mid to cheap
            org_monthly_margin = 100.0
            if req.monthly_revenue_usd > 0:
                org_monthly_margin = ((req.monthly_revenue_usd - req.monthly_spend_usd) / req.monthly_revenue_usd) * 100.0
            
            if org_monthly_margin < 25.0 and not req.using_byok:
                if tier == "high":
                    tier = "mid"
                    reasons.append(f"MONTHLY_MARGIN_GUARD:org_margin={org_monthly_margin:.1f}%<25%→mid")
                elif tier == "mid":
                    tier = "cheap"
                    reasons.append(f"MONTHLY_MARGIN_GUARD:org_margin={org_monthly_margin:.1f}%<25%→cheap")

            # Rule 4.8 — Confidence-Based Escalation
            # If routing confidence is uncertain (< 0.70) and plan is not enterprise, we downgrade initial tier
            # to mid (if high) to prevent expensive premium leakage on uncertain routing decisions.
            initial_confidence = 1.0
            if req.cache_probability >= 0.70:
                initial_confidence = 0.95
            else:
                initial_confidence = 0.90 if comp_score.recommended_tier == "high" else 0.95
                if system_state == "PRESSURED":
                    initial_confidence -= 0.15
                if req.risk_score > 0.40:
                    initial_confidence -= 0.10
            
            initial_confidence = max(0.1, min(1.0, round(initial_confidence, 2)))
            if initial_confidence < 0.70 and tier == "high" and plan != "enterprise":
                tier = "mid"
                reasons.append(f"CONFIDENCE_ESCALATION:low_conf={initial_confidence:.2f}→mid")

            # Enforce Hard Tier Execution Caps
            # Skip tier caps for explicit mode requests (architect, premium)
            is_premium_allowed = caps.is_premium_allowed_sync(req.user_id, req.plan_code)
            if not is_premium_allowed and tier == "high" and mode not in ("architect", "premium"):
                tier = "mid"
                reasons.append("TIER_CAP_EXCEEDED:high_tier_restricted→mid")

            # Rule 5 — Plan gate
            if not req.using_byok:
                constraints = get_model_constraints(plan)
                if tier not in constraints.allowed_tiers:
                    tier = constraints.max_tier
                    reasons.append(f"PLAN_GATE:{plan}→{tier}")

            # Rule 6 — Risk soft-downgrade
            if req.risk_score >= RISK_DOWNGRADE_THRESHOLD and tier == "high" and mode != "premium":
                tier = "mid"
                risk_flags.append(f"risk_soft_downgrade={req.risk_score:.2f}")
                reasons.append(f"RISK_SOFT:→mid")

            # Rule 7 — Low balance downgrade
            elif not req.using_byok and req.wallet_balance < LOW_BALANCE_THRESHOLD and mode != "premium":
                if tier == "high":
                    tier = "mid"
                    reasons.append(f"LOW_BAL:→mid")
                elif tier == "mid":
                    tier = "cheap"
                    force_compression = True
                    reasons.append(f"LOW_BAL:→cheap+compress")

        # Rule 8 — Force tier override
        if req.force_tier:
            tier = req.force_tier
            reasons.append(f"FORCE:{tier}")

        # Rule 9 — Dynamic weighter selects provider (with P10 intent bias)
        weighter = get_weighter()
        registry = get_registry()
        weighted = weighter.compute_weights(tier, intent_class=detected_intent)

        # Filter based on policy
        for w in weighted:
            spec = registry.get(w.provider_id)
            if spec and policy.is_provider_blocked(spec):
                w.is_eligible = False
                w.final_weight = 0.0

        # ── Coordinator: exclude frozen routes ───────────────────────────────
        try:
            _coord = get_runtime_coordinator()
            is_dedicated = plan == "enterprise"
            for w in weighted:
                # Dedicated Enterprise routing pools bypass standard coordinator freezes
                if _coord.is_route_frozen_sync(w.provider_id) and not is_dedicated:
                    if w.is_eligible:  # log once per provider
                        reasons.append(f"COORD_FROZEN:{w.provider_id}")
                    w.is_eligible = False
                    w.final_weight = 0.0
        except Exception:
            pass

        # ── P11: Capability filtering ─────────────────────────────────────────
        # Auto-detect long-context requirement from token count
        _long_ctx = req.require_long_context
        if (
            not _long_ctx
            and req.estimated_input_tokens is not None
            and req.estimated_input_tokens > 64_000
        ):
            _long_ctx = True
            reasons.append("CAP_REQ:long_context(auto→>64k)")

        cap_requirements: List[Tuple[str, float, str]] = []  # (dimension, threshold, label)
        if req.require_structured_output:
            cap_requirements.append(("structured_output_reliability", 0.85, "structured_output"))
        if req.require_tool_calling:
            cap_requirements.append(("tool_calling_reliability", 0.82, "tool_calling"))
        if _long_ctx:
            cap_requirements.append(("long_context_robustness", 0.85, "long_context"))
        if req.require_code_edit:
            cap_requirements.append(("code_edit_fidelity", 0.85, "code_edit"))

        if cap_requirements:
            try:
                from services.routing.capability_matrix import get_model_capabilities
                for w in weighted:
                    if not w.is_eligible:
                        continue
                    caps = get_model_capabilities(w.provider_id, w.model_id)
                    for (dimension, threshold, label) in cap_requirements:
                        if not caps.meets_threshold(dimension, threshold):
                            w.is_eligible  = False
                            w.final_weight = 0.0
                            reasons.append(f"CAP_FILTER:{w.provider_id}/{w.model_id}→{label}<{threshold}")
                            break
            except Exception:
                pass  # non-fatal: proceed without capability filtering

        # ── Regional filter: only include providers that serve this region ──────
        req_region = getattr(req, "region", "global").lower()
        if req_region and req_region != "global":
            from services.routing.provider_registry import Region
            try:
                region_enum = Region(req_region)
                for w in weighted:
                    spec = registry.get(w.provider_id)
                    if spec and w.is_eligible:
                        if region_enum not in spec.regions and Region.GLOBAL not in spec.regions:
                            w.is_eligible = False
                            w.final_weight = 0.0
                            reasons.append(f"REGION_FILTER:{w.provider_id}")
            except ValueError:
                pass  # unknown region → no filtering

        # Provider-Specific Escalation Budgets
        # openai / GPT-4o has High cost sensitivity -> aggressively scale down raw weight by 90%
        # if wallet balance is low (< 100) or under system pressured state.
        if not req.using_byok and (req.wallet_balance < 100 or system_state == "PRESSURED"):
            for w in weighted:
                if w.provider_id == "openai" and tier == "high":
                    w.raw_weight *= 0.1
                    reasons.append("BUDGET_SENSITIVITY:openai_gpt4o_deprioritized")

        # Re-normalize final_weights of remaining eligible providers
        total_weight = sum(w.raw_weight for w in weighted if w.is_eligible)
        if total_weight > 0:
            for w in weighted:
                if w.is_eligible:
                    w.final_weight = round(w.raw_weight / total_weight, 6)
                else:
                    w.final_weight = 0.0
        else:
            # Fallback if no providers are eligible
            eligible_count = sum(1 for w in weighted if w.is_eligible)
            for w in weighted:
                w.final_weight = 1.0 / eligible_count if w.is_eligible and eligible_count > 0 else 0.0

        selected = None

        # Cheapest-provider cache check bias
        if req.cache_probability >= 0.70:
            for w in weighted:
                if w.provider_id == "groq" and w.is_eligible:
                    selected = w
                    reasons.append("CACHE_BIAS:groq")
                    break
            if not selected:
                eligible_candidates = [w for w in weighted if w.is_eligible]
                if eligible_candidates:
                    selected = max(eligible_candidates, key=lambda x: x.cost_score)
                    reasons.append(f"CACHE_BIAS:{selected.provider_id}")

        # OpenAI Latency Spike rule
        if not selected:
            is_coding = any(kw in req.raw_input.lower() for kw in ["def ", "class ", "import ", "const ", "let ", "function", "fn ", "fn(", "code"])
            openai_spec = registry.get("openai")
            openai_p95 = openai_spec.latency.p95_ms if openai_spec else 0
            if is_coding and openai_p95 > 3000:
                gemini_spec = registry.get("gemini")
                if gemini_spec and gemini_spec.is_available():
                    for w in weighted:
                        if w.provider_id == "gemini" and w.is_eligible:
                            selected = w
                            reasons.append("ADAPTIVE:openai_latency_spike→gemini")
                            break

        if not selected:
            selected = weighter.select_provider(tier=tier, weighted=weighted, strategy="weighted_random")

        # Anthropic Error Spike rule
        anthropic_spec = registry.get("anthropic")
        anthropic_success = anthropic_spec.reliability.success_rate if anthropic_spec else 1.0
        if anthropic_success < 0.90:
            os.environ["BYPASS_ENTERPRISE_SAFE_MODE"] = "1"
            reasons.append("ADAPTIVE:anthropic_error_spike→bypass_safe_mode")
        else:
            os.environ["BYPASS_ENTERPRISE_SAFE_MODE"] = "0"

        # Honour preferred_provider hint
        has_override = any(x in "".join(reasons) for x in ["EMERGENCY", "RISK", "PLAN_GATE", "LOW_BAL"])
        if req.preferred_provider and weighted and (not has_override or not selected):
            for w in weighted:
                if w.provider_id == req.preferred_provider and w.is_eligible:
                    selected = w
                    reasons.append(f"PREFERRED:{req.preferred_provider}")
                    break

        if not selected:
            sel_prov, sel_model = "groq", "llama-3.1-8b-instant"
            tier = "cheap"
            reasons.append("EMERGENCY_FB:groq")
            degraded = True
        else:
            sel_prov, sel_model = selected.provider_id, selected.model_id

        # Rule 10 — Cost estimation
        predictor = get_cost_predictor()
        est = predictor.estimate(
            sel_prov, sel_model, tier, req.raw_input, req.mode, plan,
            req.estimated_input_tokens, req.estimated_output_tokens,
        )
        cost_usd  = est.estimated_cost_usd if est else 0.0
        per1m_in  = est.per_1m_input_usd   if est else 0.0
        per1m_out = est.per_1m_output_usd  if est else 0.0

        # Rule 11 — Margin guard with Economic Attack Circuit Breaker
        margin = predictor.compute_margin(cost_usd, req.monthly_revenue_usd, req.monthly_spend_usd, plan)
        
        # Economic Attack Circuit Breaker: If margin is extremely degraded (margin < 0),
        # but the current request's risk score is clean, we assume the tenant is under an economic gaming attack
        # and bypass the global margin-based downgrade to protect legitimate clean users.
        is_suspicious_spend = margin < 0 and req.monthly_spend_usd > 0
        is_clean_user = req.risk_score < RISK_DOWNGRADE_THRESHOLD
        
        if is_suspicious_spend and is_clean_user:
            logger.critical(
                "ECON_ATTACK_CIRCUIT_BREAKER: Tenant %s has critical margin degradation (margin=%.1f%%, spend=%.2f, revenue=%.2f) "
                "but current request user %s is clean (risk=%.2f). Bypassing global margin downgrade to protect clean user. Tenant throttling recommended.",
                req.org_id or "unknown", margin, req.monthly_spend_usd, req.monthly_revenue_usd, req.user_id, req.risk_score
            )
            reasons.append("ECON_CB:bypass_downgrade")
        else:
            if margin < MARGIN_FLOOR_PCT and tier == "high":
                tier = "mid"
                reasons.append(f"MARGIN:<{MARGIN_FLOOR_PCT:.0f}%→mid")
                degraded = True
                w2 = weighter.compute_weights("mid")
                s2 = weighter.select_provider("mid", w2)
                if s2:
                    sel_prov, sel_model = s2.provider_id, s2.model_id
            elif margin < 0 and tier == "mid":
                tier = "cheap"
                reasons.append(f"MARGIN_NEG→cheap")
                degraded = True

        # Rule 12 — LTV boost
        if (
            req.ltv_score >= 0.80 and req.retention_prob >= 0.70
            and tier in ("cheap", "mid")
            and plan in ("pro_plus", "team", "enterprise")
            and margin >= MARGIN_FLOOR_PCT
        ):
            tier = "high"
            reasons.append(f"LTV_BOOST:ltv={req.ltv_score:.2f}")
            degraded = False
            wh = weighter.compute_weights("high")
            sh = weighter.select_provider("high", wh)
            if sh:
                sel_prov, sel_model = sh.provider_id, sh.model_id

        # Rule 13 — Latency SLO
        spec = registry.get(sel_prov)
        p50 = spec.latency.p50_ms if spec else 500
        p95 = spec.latency.p95_ms if spec else 2000
        slo = req.max_latency_ms or LATENCY_SLO_MS.get(tier, 2000)
        meets_slo = p95 <= slo
        if not meets_slo:
            reasons.append(f"LAT_SLO_MISS:p95={p95:.0f}>slo={slo:.0f}")

        # Rule 14 — Build fallback chain
        from services.routing.fallback_orchestrator import FallbackChainBuilder
        chain = FallbackChainBuilder().build(tier, preferred_provider=req.preferred_provider, policy=policy_name)
        fallback_chain = [
            {"provider": c.provider_id, "model": c.model_id, "tier": c.tier, "level": c.fallback_level}
            for c in chain
        ]

        # Enforce Output Token Governance dynamically
        system_state = "NORMAL"
        try:
            from services.coordination.runtime_state_machine import get_state_machine
            system_state = get_state_machine().current_state().value
        except Exception:
            pass

        gov = get_output_governor()
        max_out = gov.get_max_output_tokens(
            plan_code=req.plan_code,
            system_state=system_state,
            is_retry_storm=(system_state == "PRESSURED"),
            negative_margin=(margin < 0),
        )

        # ── Routing Confidence scoring pipeline ──────────────────────────
        confidence = 1.0
        if req.cache_probability >= 0.70:
            confidence = 0.95
        else:
            # Match prompt complexity recommended tier
            if tier == comp_score.recommended_tier:
                confidence = 0.90 if tier == "high" else 0.95
            else:
                confidence = 0.70  # tier divergence reduces confidence
            
            # Penalize confidence based on negative factors
            if degraded:
                confidence -= 0.20
            if system_state == "PRESSURED":
                confidence -= 0.15
            if margin < 0:
                confidence -= 0.15
            if req.risk_score > 0.40:
                confidence -= 0.10
        
        confidence = max(0.1, min(1.0, round(confidence, 2)))

        # Action on Low Confidence (< 0.65)
        if confidence < 0.65:
            reasons.append(f"LOW_CONFIDENCE:{confidence:.2f}→reduced_cache_trust+escalated_fallbacks")
            # De-trust the semantic cache probability
            req.cache_probability = max(0.0, req.cache_probability - 0.20)
            # Inject primary Tier 2 fallback to reinforce availability
            if tier == "mid" and len(fallback_chain) > 0:
                fallback_chain.insert(0, {"provider": "openai", "model": "gpt-4o", "tier": "high", "level": 1})

        ceilings = get_cost_ceilings(plan)
        d = RoutingDecisionV2(
            provider=sel_prov, model=sel_model, tier=tier,
            fallback_chain=fallback_chain,
            estimated_cost_usd=round(cost_usd, 8),
            projected_margin_pct=round(margin, 2),
            cost_ceiling_usd=ceilings.per_request_usd,
            routing_reason=" | ".join(reasons),
            force_compression=force_compression,
            degraded=degraded,
            risk_flags=risk_flags,
            predicted_latency_p50_ms=round(p50, 1),
            predicted_latency_p95_ms=round(p95, 1),
            meets_latency_slo=meets_slo,
            cost_snapshot_ts=time.time(),
            per_1m_input_usd=per1m_in,
            per_1m_output_usd=per1m_out,
            request_id=req.request_id, user_id=req.user_id,
            policy=policy_name,
            max_output_tokens=max_out,
            routing_confidence=confidence,
        )

        # Enforce hot path synchronous in-memory metrics update
        tenant_eco.record_request(
            org_id=req.org_id,
            cost_usd=cost_usd,
            is_premium=(tier == "high"),
            is_retry=False
        )
        caps.record_routing_decision(
            user_id=req.user_id,
            plan_code=req.plan_code,
            is_premium=(tier == "high"),
        )
        
        # P9: Savings Tracking
        try:
            from services.routing.savings_tracker import get_savings_tracker
            _tracker = get_savings_tracker()
            
            if tier != "high":
                _high_proxy_cost = 0.015 # default proxy cost for high tier
                if est and est.estimated_cost_usd > 0:
                    _high_proxy_cost = max(est.estimated_cost_usd * 10, 0.015) # heuristically 10x
                opt_savings = max(0.0, _high_proxy_cost - cost_usd)
                _tracker.record_optimization_savings(opt_savings)
                
            if eqs_prevented_escalation:
                _tracker.record_escalation_prevention(max(0.0, 0.015 - cost_usd))
        except Exception as e:
            logger.debug(f"P9 ROI tracking failed: {e}")

        logger.debug(
            "routing provider=%s model=%s tier=%s cost=%.6f margin=%.1f%% confidence=%.2f dt_us=%.0f",
            d.provider, d.model, d.tier, d.estimated_cost_usd,
            d.projected_margin_pct, d.routing_confidence, (time.monotonic() - t0) * 1e6,
        )
        return d

    async def execute_with_fallback(self, decision: RoutingDecisionV2, executor, ctx):
        import asyncio
        import time as _time
        from services.routing.fallback_orchestrator import get_fallback_orchestrator
        from services.routing.tenant_economics import get_tenant_economics
        from services.routing.tier_execution_caps import get_tier_execution_caps

        exec_start = _time.monotonic()

        # ── Execute primary provider chain ─────────────────────────────────
        report, result = await get_fallback_orchestrator().execute(
            tier=decision.tier, request_id=decision.request_id,
            executor=executor, request_context=ctx,
            preferred_provider=decision.provider,
            policy=getattr(decision, "policy", None),
        )

        exec_latency_ms = (_time.monotonic() - exec_start) * 1000
        primary_success = (result is not None)

        # ── Cold Path Async Telemetry & EQS Recording ──────────────────────
        # Everything below is non-blocking. Inference has already completed.
        async def run_cold_path_telemetry():
            try:
                # 1. Emit Prometheus routing metrics
                _emit_metrics(decision)

                # 2. Redis updates for Tenant Isolation Economics
                tenant_eco = get_tenant_economics()
                await tenant_eco.record_request_async(
                    org_id=decision.user_id,
                    cost_usd=decision.estimated_cost_usd,
                    is_premium=(decision.tier == "high"),
                    is_retry=False
                )

                # 3. Redis updates for Hard Tier Caps
                caps = get_tier_execution_caps()
                await caps.record_routing_decision_async(
                    user_id=decision.user_id,
                    plan_code=decision.policy or "pro",
                    is_premium=(decision.tier == "high"),
                )

                # 4. EQS outcome signal recording (P8 Runtime Evaluation Intelligence)
                try:
                    from services.routing.runtime_evaluator import (
                        get_runtime_evaluator, OutcomeSignal
                    )
                    _eval = get_runtime_evaluator()
                    _signal = OutcomeSignal(
                        request_id=decision.request_id,
                        provider=report.final_provider or decision.provider,
                        model=report.final_model or decision.model,
                        user_id=decision.user_id,
                        plan_code=getattr(decision, "policy", None),
                        success=primary_success,
                        retry_count=max(0, report.total_attempts - 1),
                        latency_ms=exec_latency_ms,
                        cost_usd=decision.estimated_cost_usd,
                        escalated_from=(
                            decision.provider if report.final_provider != decision.provider
                            else None
                        ),
                    )
                    await _eval.record_outcome_async(_signal)
                except Exception:
                    pass  # non-fatal

                # 5. Shadow Router: fire comparative shadow request (P8)
                try:
                    from services.routing.shadow_router import get_shadow_router
                    _shadow = get_shadow_router()
                    _shadow.maybe_fire(
                        request_id=decision.request_id,
                        primary_provider=report.final_provider or decision.provider,
                        primary_model=report.final_model or decision.model,
                        primary_latency_ms=exec_latency_ms,
                        primary_cost_usd=decision.estimated_cost_usd,
                        primary_success=primary_success,
                        executor=executor,
                        request_context=ctx,
                    )
                except Exception:
                    pass  # non-fatal

            except Exception as e:
                logger.debug("Failed cold-path async routing telemetry (silently continuing): %s", e)

        asyncio.create_task(run_cold_path_telemetry())

        # ── P10: Async Runtime Learning Signal ────────────────────────────────
        # Record to learning layer non-blocking so weights improve over time.
        async def _record_learning():
            try:
                from services.routing.runtime_learning import get_runtime_learner, LearningSignal
                from services.routing.prompt_intent import PromptIntent
                _intent_val = getattr(ctx, "detected_intent", None) or "general"
                try:
                    _intent = PromptIntent(_intent_val)
                except ValueError:
                    _intent = PromptIntent.GENERAL
                _sig = LearningSignal(
                    tenant_key=decision.user_id or "anon",
                    intent=_intent,
                    provider_id=report.final_provider or decision.provider,
                    success=primary_success,
                    cost_usd=decision.estimated_cost_usd,
                    latency_ms=exec_latency_ms,
                    had_retry=(report.total_attempts > 1),
                    latency_slo_ms=decision.predicted_latency_p95_ms or 2000.0,
                )
                get_runtime_learner().record_outcome(_sig)
            except Exception:
                pass  # non-fatal

        asyncio.create_task(_record_learning())

        return report, result

    def route_with_economics(self, raw_input, mode, ctx, cache_hit_likely=False):
        """Backwards-compatible shim for legacy EconomicRoute callers."""
        import uuid
        from services.routing_economics import EconomicRoute
        req = RoutingRequest(
            request_id=str(uuid.uuid4()),
            user_id=getattr(ctx, "user_id", "unknown"),
            org_id=None,
            plan_code=getattr(ctx, "plan_code", "pro"),
            raw_input=raw_input, mode=mode,
            wallet_balance=getattr(ctx, "available_balance", Decimal("500")),
            monthly_spend_usd=getattr(ctx, "monthly_spend_usd", 0.0),
            monthly_revenue_usd=getattr(ctx, "monthly_revenue_usd", 0.0),
            ltv_score=getattr(ctx, "ltv_score", 0.5),
            retention_prob=getattr(ctx, "retention_prob", 0.7),
            cache_probability=1.0 if cache_hit_likely else 0.0,
        )
        d = self.decide(req)
        return EconomicRoute(
            tier=d.tier, provider=d.provider, model=d.model,
            routing_reason=d.routing_reason,
            projected_margin_pct=d.projected_margin_pct,
            force_compression=d.force_compression,
            estimated_cost_usd=d.estimated_cost_usd,
        )

    @staticmethod
    def _score_to_tier(score: float, mode: str) -> str:
        if mode == "fast":    return "cheap"
        if mode == "architect": return "high"
        if score < 0.25:      return "cheap"
        if score > 0.70:      return "high"
        return "mid"


def _emit_metrics(d: RoutingDecisionV2) -> None:
    try:
        from services.observability import get_or_create_counter
        get_or_create_counter(
            "routing_decision_total", "Routing decisions",
            ["provider", "model", "tier", "degraded"],
        ).labels(
            provider=d.provider, model=d.model, tier=d.tier,
            degraded=str(d.degraded).lower(),
        ).inc()
    except Exception:
        pass


_engine: Optional[AIRoutingEconomicsEngine] = None


def get_routing_engine() -> AIRoutingEconomicsEngine:
    global _engine
    if _engine is None:
        _engine = AIRoutingEconomicsEngine()
    return _engine
