"""
services/routing/explainability.py
───────────────────────────────────
Runtime Explainability Engine

Converts raw RoutingDecisionV2 data + precedence graph traces into
structured, human-readable explanations for:

  - Operator dashboards (why did this request go to Gemini?)
  - Enterprise customers (audit trail for compliance)
  - Debugging (which rule caused the provider change?)

The ExplanationBuilder consumes the decision + trace and produces:

  ExplainedDecision
    ├── summary_line    — single-sentence headline
    ├── reasons         — ordered list of human-readable reason strings
    ├── provider_facts  — live stats on the chosen provider
    ├── alternatives    — what was considered but not chosen
    └── savings_note    — any cost/cache savings captured

Usage::
    builder  = get_explanation_builder()
    explained = builder.explain(decision, trace=trace_entries)
    print(explained.summary_line)
    print(explained.to_dashboard_dict())
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class ProviderFact:
    provider_id:   str
    model_id:      str
    tier:          str
    latency_p95:   float
    margin_pct:    float
    saturation_pct: float
    hourly_cost:   float
    is_chosen:     bool
    exclusion_reason: Optional[str] = None


@dataclass
class ExplainedDecision:
    request_id:    str
    timestamp:     float
    summary_line:  str
    reasons:       List[str]
    provider_facts: List[ProviderFact]
    alternatives_considered: int
    alternatives_excluded:   int
    savings_note:  Optional[str]
    state_at_decision: str
    policy_applied:    str

    def to_dashboard_dict(self) -> dict:
        return {
            "request_id":   self.request_id,
            "summary":      self.summary_line,
            "decision_reasons": self.reasons,
            "state":        self.state_at_decision,
            "policy":       self.policy_applied,
            "chosen_provider": next(
                (f.__dict__ for f in self.provider_facts if f.is_chosen), {}
            ),
            "alternatives_considered": self.alternatives_considered,
            "alternatives_excluded":   self.alternatives_excluded,
            "savings_note": self.savings_note,
            "timestamp":    self.timestamp,
        }

    def to_human_text(self) -> str:
        """Multi-line human-readable explanation."""
        lines = [
            f"📋 {self.summary_line}",
            "",
            f"🌐 System state: {self.state_at_decision}",
            f"📜 Policy applied: {self.policy_applied}",
            "",
            "🔍 Decision reasoning:",
        ]
        for i, r in enumerate(self.reasons, 1):
            lines.append(f"   {i}. {r}")

        chosen = next((f for f in self.provider_facts if f.is_chosen), None)
        if chosen:
            lines += [
                "",
                f"✅ Chosen provider: {chosen.provider_id} / {chosen.model_id} ({chosen.tier} tier)",
                f"   • Latency p95: {chosen.latency_p95:.0f}ms",
                f"   • Margin: {chosen.margin_pct:.1f}%",
                f"   • Saturation: {chosen.saturation_pct:.0%}",
            ]

        if self.savings_note:
            lines.append(f"\n💰 {self.savings_note}")

        excluded = [f for f in self.provider_facts if not f.is_chosen and f.exclusion_reason]
        if excluded:
            lines.append("\n❌ Excluded providers:")
            for f in excluded:
                lines.append(f"   • {f.provider_id}: {f.exclusion_reason}")

        return "\n".join(lines)


class ExplanationBuilder:
    """Builds ExplainedDecision from routing artefacts."""

    def explain(
        self,
        decision,                        # RoutingDecisionV2
        *,
        trace: Optional[List[Any]] = None,   # list[ExplanationEntry] from PrecedenceGraph
        runtime_state: str = "NORMAL",
    ) -> ExplainedDecision:
        """
        Build a full ExplainedDecision from a routing decision and optional trace.
        """
        # ── Parse raw routing reasons ─────────────────────────────────────────
        reasons_raw = decision.routing_reason.split(" | ") if decision.routing_reason else []
        reasons = [self._humanize_reason(r) for r in reasons_raw if r]

        # ── Incorporate precedence trace ──────────────────────────────────────
        if trace:
            for entry in trace:
                if hasattr(entry, "human_label") and entry.action in ("excluded", "preferred"):
                    human = entry.human_label()
                    if human not in reasons:
                        reasons.append(human)

        # ── Provider facts ────────────────────────────────────────────────────
        provider_facts = self._gather_provider_facts(decision)

        # ── Savings note ──────────────────────────────────────────────────────
        savings_note = None
        reason_str   = " ".join(reasons_raw)
        if "CACHE" in reason_str:
            savings_note = "Cache reuse detected — API call avoided, cost reduced"
        elif decision.tier == "cheap" and not decision.degraded:
            savings_note = f"Low-complexity request routed cheaply — estimated cost ${decision.estimated_cost_usd:.5f}"

        # ── Summary line ──────────────────────────────────────────────────────
        summary = self._build_summary(decision, runtime_state, reasons_raw)

        return ExplainedDecision(
            request_id=decision.request_id,
            timestamp=time.time(),
            summary_line=summary,
            reasons=reasons if reasons else ["Standard optimization routing applied"],
            provider_facts=provider_facts,
            alternatives_considered=len(provider_facts),
            alternatives_excluded=sum(1 for f in provider_facts if not f.is_chosen and f.exclusion_reason),
            savings_note=savings_note,
            state_at_decision=runtime_state,
            policy_applied=getattr(decision, "policy", "default") or "default",
        )

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _humanize_reason(self, code: str) -> str:
        """Convert internal reason codes to human-readable strings."""
        mapping = {
            "EMERGENCY:balance":   "⚠️ Wallet balance critically low — emergency cheap routing",
            "RISK:score":          "🚫 High-risk request detected — downgraded to cheap tier",
            "CACHE:p=":            "♻️ Cache reuse probability high — routed to cheapest provider",
            "complexity=":         "🧠 Complexity analysis",
            "PLAN_GATE":           "📋 Plan tier restriction applied",
            "RISK_SOFT":           "⚠️ Moderate risk — downgraded from high to mid tier",
            "LOW_BAL":             "💳 Low wallet balance — tier reduced",
            "FORCE:":              "🔧 Forced tier override applied",
            "COORD_OVERRIDE":      "🚨 Emergency coordinator policy override active",
            "COORD_FROZEN":        "❄️ Provider frozen by coordinator (quarantine)",
            "REGION_FILTER":       "🌍 Provider excluded by regional policy",
            "ADAPTIVE:openai_latency_spike": "📡 OpenAI latency spike — re-routed to Gemini",
            "ADAPTIVE:anthropic_error_spike": "📡 Anthropic error spike — bypassed safe mode",
            "CACHE_BIAS":          "♻️ Cache affinity bias — cheapest provider preferred",
            "MARGIN:<":            "📉 Margin below floor — downgraded to mid tier",
            "MARGIN_NEG":          "📉 Negative margin — downgraded to cheap tier",
            "LTV_BOOST":           "⭐ High-LTV user boost — upgraded to premium tier",
            "LAT_SLO_MISS":        "⏱️ Latency SLO not met — noted in trace",
            "PREFERRED":           "👤 User preferred provider honoured",
            "ECON_CB":             "🛡️ Economic attack circuit breaker — protecting clean user",
            "EMERGENCY_FB":        "🆘 Emergency fallback — all primary providers unavailable",
        }
        for key, human in mapping.items():
            if code.startswith(key):
                detail = code[len(key):]
                return f"{human} ({detail})" if detail else human
        return code  # fallback: return as-is

    def _build_summary(self, decision, state: str, reasons_raw: List[str]) -> str:
        reason_str = " ".join(reasons_raw)
        if "EMERGENCY_FB" in reason_str:
            return f"⚠️ Request routed to {decision.provider} (emergency fallback — all primaries unavailable)"
        if "COORD_FROZEN" in reason_str:
            return f"🔀 Request re-routed to {decision.provider} — preferred provider frozen"
        if "CACHE:p=" in reason_str:
            return f"♻️ Request handled by {decision.provider} — cache reuse path active"
        if "ADAPTIVE:openai_latency_spike" in reason_str:
            return f"📡 Request routed to {decision.provider} — OpenAI latency elevated, Gemini preferred"
        if state == "EMERGENCY":
            return f"🚨 Emergency mode — request forced to {decision.provider} ({decision.tier} tier)"
        if decision.degraded:
            return f"⚡ Degraded routing — request served by {decision.provider} ({decision.tier} tier)"
        return (
            f"✅ Request routed to {decision.provider} / {decision.model} "
            f"({decision.tier} tier, ${decision.estimated_cost_usd:.5f})"
        )

    def _gather_provider_facts(self, decision) -> List[ProviderFact]:
        facts: List[ProviderFact] = []
        try:
            from services.routing.provider_registry import get_registry
            from services.routing.profitability_engine import get_profitability_engine
            from services.routing.economic_stability import get_economic_stability
            registry  = get_registry()
            profit_eng = get_profitability_engine()
            stability  = get_economic_stability()

            # Chosen provider
            chosen_spec = registry.get(decision.provider)
            if chosen_spec:
                facts.append(ProviderFact(
                    provider_id=decision.provider,
                    model_id=decision.model,
                    tier=decision.tier,
                    latency_p95=chosen_spec.latency.p95_ms,
                    margin_pct=profit_eng.get_provider_margin_sync(decision.provider) * 100,
                    saturation_pct=1.0 - stability.get_saturation_factor_sync(decision.provider),
                    hourly_cost=stability.get_hourly_cost_sync(decision.provider),
                    is_chosen=True,
                ))

            # Fallback chain (considered but not chosen)
            for fb in getattr(decision, "fallback_chain", []):
                if fb.get("provider") != decision.provider:
                    spec = registry.get(fb["provider"])
                    if spec:
                        facts.append(ProviderFact(
                            provider_id=fb["provider"],
                            model_id=fb.get("model", ""),
                            tier=fb.get("tier", ""),
                            latency_p95=spec.latency.p95_ms,
                            margin_pct=profit_eng.get_provider_margin_sync(fb["provider"]) * 100,
                            saturation_pct=1.0 - stability.get_saturation_factor_sync(fb["provider"]),
                            hourly_cost=stability.get_hourly_cost_sync(fb["provider"]),
                            is_chosen=False,
                            exclusion_reason="fallback (not triggered)",
                        ))
        except Exception as exc:
            logger.debug("explainability._gather_provider_facts failed: %s", exc)

        return facts


# ── Singleton ──────────────────────────────────────────────────────────────────

_builder: Optional[ExplanationBuilder] = None


def get_explanation_builder() -> ExplanationBuilder:
    global _builder
    if _builder is None:
        _builder = ExplanationBuilder()
    return _builder
