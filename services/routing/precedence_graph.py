"""
services/routing/precedence_graph.py
──────────────────────────────────────
Deterministic Policy Precedence Graph

Resolves conflicting routing directives via a strict 6-layer hierarchy so
every routing decision is predictable and auditable.

Layer priority (highest → lowest):
  1. EMERGENCY   – coordinator freeze, emergency override
  2. COMPLIANCE  – DPA whitelist, GDPR/SOC2 subprocessor rules
  3. AVAILABILITY – circuit breaker state, health tracker
  4. USER_PREF   – BYOK, preferred_provider hint, plan tier gate
  5. PROFITABILITY – margin guard, budget cap, saturation penalty
  6. OPTIMIZATION – quality score, latency SLO, cache affinity

Each layer:
  - receives the current candidate list
  - may exclude candidates (mark ineligible)
  - MUST append an ExplanationEntry to the trace list
  - must never ADD candidates (only filter)

Usage::
    graph = PrecedencGraph()
    candidates, trace = graph.resolve(req, candidates)
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import IntEnum
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)


# ── Precedence layers ─────────────────────────────────────────────────────────

class PrecedenceLayer(IntEnum):
    EMERGENCY      = 1   # highest — always wins
    COMPLIANCE     = 2
    AVAILABILITY   = 3
    USER_PREF      = 4
    PROFITABILITY  = 5
    OPTIMIZATION   = 6   # lowest — only applied when no higher layer decides


LAYER_LABELS = {
    PrecedenceLayer.EMERGENCY:     "Emergency",
    PrecedenceLayer.COMPLIANCE:    "Compliance",
    PrecedenceLayer.AVAILABILITY:  "Availability",
    PrecedenceLayer.USER_PREF:     "User Preference",
    PrecedenceLayer.PROFITABILITY: "Profitability",
    PrecedenceLayer.OPTIMIZATION:  "Optimization",
}


# ── Explanation entry (one per layer per candidate exclusion or pass) ─────────

@dataclass
class ExplanationEntry:
    layer:       PrecedenceLayer
    layer_label: str
    action:      str         # "excluded" | "passed" | "preferred" | "no_op"
    provider:    str         # which provider this entry concerns, or "*" for all
    reason:      str         # human-readable reason
    timestamp:   float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "layer":   self.layer_label,
            "action":  self.action,
            "provider": self.provider,
            "reason":  self.reason,
        }

    def human_label(self) -> str:
        """One-line human explanation for the dashboard."""
        if self.action == "excluded":
            return f"❌ {self.provider} excluded by {self.layer_label}: {self.reason}"
        if self.action == "preferred":
            return f"✅ {self.provider} preferred by {self.layer_label}: {self.reason}"
        if self.action == "passed":
            return f"✔ All providers passed {self.layer_label} check"
        return f"ℹ {self.layer_label}: {self.reason}"


# ── Candidate (thin wrapper passed between layers) ────────────────────────────

@dataclass
class RouteCandidate:
    provider_id:  str
    model_id:     str
    tier:         str
    is_eligible:  bool = True
    weight:       float = 1.0
    exclusion_layer: Optional[PrecedenceLayer] = None
    exclusion_reason: Optional[str] = None


# ── The Graph ────────────────────────────────────────────────────────────────

class PrecedenceGraph:
    """
    Applies each layer in strict priority order.
    Stops filtering as soon as at least one candidate remains eligible.
    If a layer would remove ALL candidates, it is skipped (safety net) and a
    warning is logged.
    """

    def resolve(
        self,
        req,                        # RoutingRequest
        candidates: List[RouteCandidate],
        *,
        coordinator=None,
        policy=None,
    ) -> Tuple[List[RouteCandidate], List[ExplanationEntry]]:
        """
        Main entry point.

        Returns:
            (filtered_candidates, trace)
        """
        trace: List[ExplanationEntry] = []

        layers = [
            (PrecedenceLayer.EMERGENCY,     self._layer_emergency),
            (PrecedenceLayer.COMPLIANCE,    self._layer_compliance),
            (PrecedenceLayer.AVAILABILITY,  self._layer_availability),
            (PrecedenceLayer.USER_PREF,     self._layer_user_pref),
            (PrecedenceLayer.PROFITABILITY, self._layer_profitability),
            (PrecedenceLayer.OPTIMIZATION,  self._layer_optimization),
        ]

        for layer_id, fn in layers:
            before_eligible = [c for c in candidates if c.is_eligible]
            if not before_eligible:
                break  # no candidates remain, no point running further layers

            fn(req, candidates, trace, coordinator=coordinator, policy=policy)

            after_eligible = [c for c in candidates if c.is_eligible]
            if not after_eligible and before_eligible:
                # Layer would have zeroed out all candidates — roll back
                logger.warning(
                    "precedence_graph.safety_net layer=%s would eliminate all candidates — skipping",
                    LAYER_LABELS[layer_id],
                )
                for c in before_eligible:
                    c.is_eligible = True
                    c.exclusion_layer = None
                    c.exclusion_reason = None
                trace.append(ExplanationEntry(
                    layer=layer_id,
                    layer_label=LAYER_LABELS[layer_id],
                    action="safety_net",
                    provider="*",
                    reason="Layer would exclude all candidates — overridden for safety",
                ))

        return candidates, trace

    # ── Layer 1: Emergency ────────────────────────────────────────────────────

    def _layer_emergency(self, req, candidates, trace, *, coordinator=None, **_):
        """Coordinator freeze + emergency override."""
        from services.coordination.runtime_coordinator import get_runtime_coordinator
        coord = coordinator or get_runtime_coordinator()

        for c in candidates:
            if not c.is_eligible:
                continue
            if coord.is_route_frozen_sync(c.provider_id):
                c.is_eligible = False
                c.exclusion_layer = PrecedenceLayer.EMERGENCY
                c.exclusion_reason = "route frozen by coordinator"
                trace.append(ExplanationEntry(
                    layer=PrecedenceLayer.EMERGENCY,
                    layer_label=LAYER_LABELS[PrecedenceLayer.EMERGENCY],
                    action="excluded",
                    provider=c.provider_id,
                    reason="Provider route frozen (coordinator quarantine)",
                ))

        if any(c.is_eligible for c in candidates):
            trace.append(ExplanationEntry(
                layer=PrecedenceLayer.EMERGENCY,
                layer_label=LAYER_LABELS[PrecedenceLayer.EMERGENCY],
                action="passed",
                provider="*",
                reason="No active freeze on remaining candidates",
            ))

    # ── Layer 2: Compliance ───────────────────────────────────────────────────

    def _layer_compliance(self, req, candidates, trace, *, policy=None, **_):
        """DPA whitelist / subprocessor compliance."""
        try:
            from services.compliance_engine import SubprocessorWhitelist
            wl = SubprocessorWhitelist()
            excluded_any = False
            for c in candidates:
                if not c.is_eligible:
                    continue
                if not wl.check_provider(c.provider_id):
                    c.is_eligible = False
                    c.exclusion_layer = PrecedenceLayer.COMPLIANCE
                    c.exclusion_reason = "not an approved DPA subprocessor"
                    trace.append(ExplanationEntry(
                        layer=PrecedenceLayer.COMPLIANCE,
                        layer_label=LAYER_LABELS[PrecedenceLayer.COMPLIANCE],
                        action="excluded",
                        provider=c.provider_id,
                        reason="Provider not on DPA/GDPR subprocessor whitelist",
                    ))
                    excluded_any = True
            if not excluded_any:
                trace.append(ExplanationEntry(
                    layer=PrecedenceLayer.COMPLIANCE,
                    layer_label=LAYER_LABELS[PrecedenceLayer.COMPLIANCE],
                    action="passed",
                    provider="*",
                    reason="All candidates pass subprocessor whitelist",
                ))
        except Exception:
            trace.append(ExplanationEntry(
                layer=PrecedenceLayer.COMPLIANCE,
                layer_label=LAYER_LABELS[PrecedenceLayer.COMPLIANCE],
                action="no_op",
                provider="*",
                reason="Compliance engine unavailable — skipped",
            ))

    # ── Layer 3: Availability ─────────────────────────────────────────────────

    def _layer_availability(self, req, candidates, trace, **_):
        """Circuit breaker state + provider health tracker."""
        try:
            from services.circuit_breaker import get_circuit_breaker
        except ImportError:
            trace.append(ExplanationEntry(
                layer=PrecedenceLayer.AVAILABILITY,
                layer_label=LAYER_LABELS[PrecedenceLayer.AVAILABILITY],
                action="no_op", provider="*",
                reason="Circuit breaker not available — skipped",
            ))
            return

        # Use sync check to stay in the hot-path budget
        for c in candidates:
            if not c.is_eligible:
                continue
            try:
                breaker = get_circuit_breaker(c.provider_id, model=c.model_id)
                # Synchronous approximation: check internal state without awaiting
                is_open = getattr(breaker, "_state", None) == "open" or \
                          getattr(breaker, "is_open_sync", lambda: False)()
                if is_open:
                    c.is_eligible = False
                    c.exclusion_layer = PrecedenceLayer.AVAILABILITY
                    c.exclusion_reason = "circuit breaker open"
                    trace.append(ExplanationEntry(
                        layer=PrecedenceLayer.AVAILABILITY,
                        layer_label=LAYER_LABELS[PrecedenceLayer.AVAILABILITY],
                        action="excluded",
                        provider=c.provider_id,
                        reason="Circuit breaker is open — provider unavailable",
                    ))
            except Exception:
                pass  # non-fatal: leave candidate eligible

        if any(c.is_eligible for c in candidates):
            trace.append(ExplanationEntry(
                layer=PrecedenceLayer.AVAILABILITY,
                layer_label=LAYER_LABELS[PrecedenceLayer.AVAILABILITY],
                action="passed",
                provider="*",
                reason="Remaining candidates have open circuit breakers passed",
            ))

    # ── Layer 4: User Preference ──────────────────────────────────────────────

    def _layer_user_pref(self, req, candidates, trace, **_):
        """BYOK, preferred provider, plan tier constraints."""
        preferred = getattr(req, "preferred_provider", None)
        plan      = getattr(req, "plan_code", "free")

        # Plan tier gate: free users cannot use high-tier providers
        restricted_providers_for_free = {"anthropic", "openai_gpt4o"}  # example
        if plan in ("free", "starter"):
            for c in candidates:
                if not c.is_eligible:
                    continue
                if c.tier == "high" and c.provider_id in restricted_providers_for_free:
                    c.is_eligible = False
                    c.exclusion_layer = PrecedenceLayer.USER_PREF
                    c.exclusion_reason = f"plan {plan} cannot access high-tier"
                    trace.append(ExplanationEntry(
                        layer=PrecedenceLayer.USER_PREF,
                        layer_label=LAYER_LABELS[PrecedenceLayer.USER_PREF],
                        action="excluded",
                        provider=c.provider_id,
                        reason=f"Plan '{plan}' is restricted from high-tier access",
                    ))

        # Preferred provider boost (does not exclude others)
        if preferred:
            for c in candidates:
                if c.is_eligible and c.provider_id == preferred:
                    c.weight = c.weight * 2.0
                    trace.append(ExplanationEntry(
                        layer=PrecedenceLayer.USER_PREF,
                        layer_label=LAYER_LABELS[PrecedenceLayer.USER_PREF],
                        action="preferred",
                        provider=c.provider_id,
                        reason=f"User preferred provider '{preferred}' — weight doubled",
                    ))
                    break

    # ── Layer 5: Profitability ────────────────────────────────────────────────

    def _layer_profitability(self, req, candidates, trace, **_):
        """Margin guard, budget cap check, saturation penalty."""
        try:
            from services.routing.profitability_engine import get_profitability_engine
            from services.routing.economic_stability import get_economic_stability
            eng      = get_profitability_engine()
            stability = get_economic_stability()
        except Exception:
            trace.append(ExplanationEntry(
                layer=PrecedenceLayer.PROFITABILITY,
                layer_label=LAYER_LABELS[PrecedenceLayer.PROFITABILITY],
                action="no_op", provider="*",
                reason="Profitability engine unavailable — skipped",
            ))
            return

        for c in candidates:
            if not c.is_eligible:
                continue
            margin = eng.get_provider_margin_sync(c.provider_id)
            # Apply saturation penalty as weight reduction (does not exclude)
            saturation_factor = stability.get_saturation_factor_sync(c.provider_id)
            c.weight *= saturation_factor

            if saturation_factor < 0.5:
                trace.append(ExplanationEntry(
                    layer=PrecedenceLayer.PROFITABILITY,
                    layer_label=LAYER_LABELS[PrecedenceLayer.PROFITABILITY],
                    action="preferred",
                    provider=c.provider_id,
                    reason=f"High saturation detected (factor={saturation_factor:.2f}) — weight reduced",
                ))

            # Hard exclusion only if margin is deeply negative AND budget cap breached
            over_budget = stability.is_over_budget_sync(c.provider_id)
            if margin < -0.10 and over_budget:
                c.is_eligible = False
                c.exclusion_layer = PrecedenceLayer.PROFITABILITY
                c.exclusion_reason = f"margin={margin:.2%} and over hourly budget"
                trace.append(ExplanationEntry(
                    layer=PrecedenceLayer.PROFITABILITY,
                    layer_label=LAYER_LABELS[PrecedenceLayer.PROFITABILITY],
                    action="excluded",
                    provider=c.provider_id,
                    reason=f"Provider margin deeply negative ({margin:.1%}) and hourly budget cap exceeded",
                ))

    # ── Layer 6: Optimization ────────────────────────────────────────────────

    def _layer_optimization(self, req, candidates, trace, **_):
        """Quality score, latency SLO, cache affinity — weight adjustments only."""
        max_lat = getattr(req, "max_latency_ms", None)
        try:
            from services.routing.provider_registry import get_registry
            registry = get_registry()
        except Exception:
            registry = None

        if registry and max_lat:
            for c in candidates:
                if not c.is_eligible:
                    continue
                spec = registry.get(c.provider_id)
                if spec and spec.latency.p95_ms > max_lat:
                    # Soft penalty, not hard exclusion
                    c.weight *= 0.3
                    trace.append(ExplanationEntry(
                        layer=PrecedenceLayer.OPTIMIZATION,
                        layer_label=LAYER_LABELS[PrecedenceLayer.OPTIMIZATION],
                        action="preferred",
                        provider=c.provider_id,
                        reason=f"p95 latency {spec.latency.p95_ms:.0f}ms exceeds SLO {max_lat:.0f}ms — weight reduced",
                    ))

        if any(c.is_eligible for c in candidates):
            trace.append(ExplanationEntry(
                layer=PrecedenceLayer.OPTIMIZATION,
                layer_label=LAYER_LABELS[PrecedenceLayer.OPTIMIZATION],
                action="passed",
                provider="*",
                reason="Optimization layer applied weight adjustments",
            ))


# ── Singleton ─────────────────────────────────────────────────────────────────

_graph: Optional[PrecedenceGraph] = None


def get_precedence_graph() -> PrecedenceGraph:
    global _graph
    if _graph is None:
        _graph = PrecedenceGraph()
    return _graph
