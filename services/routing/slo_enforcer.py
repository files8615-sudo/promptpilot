"""
SLO Enforcer — Runtime SLO targets validation and state machine integration.
Provides formal tracking of service level objectives and triggers state mitigations.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List, Optional
from services.coordination.runtime_state_machine import get_state_machine, RuntimeState

logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class SLOResult:
    metric: str
    target: str
    actual: float
    violated: bool

class SLOEnforcer:
    """
    Tracks and validates active Service Level Objectives (SLOs).
    Translates SLO failures directly into global state machine transitions.
    """
    def __init__(self) -> None:
        # SLO thresholds
        self.targets = {
            "p95_latency_ms": 4000.0,
            "cache_hit_rate": 0.35,
            "retry_storm_rate": 0.03,
            "margin_floor": 0.25,
            "provider_saturation": 0.80,
            "premium_escalation": 0.15,
            "replay_regression": 0.05,
        }

    def evaluate_slos(
        self,
        p95_latency_ms: float,
        cache_hit_rate: float,
        retry_storm_rate: float,
        margin_floor: float,
        provider_saturation: float,
        premium_escalation: float,
        replay_regression: float,
    ) -> Dict[str, SLOResult]:
        """
        Validate all runtime metrics against defined SLOs.
        """
        results = {
            "p95_latency_ms": SLOResult(
                "p95_latency_ms", "< 4000ms", p95_latency_ms, p95_latency_ms > self.targets["p95_latency_ms"]
            ),
            "cache_hit_rate": SLOResult(
                "cache_hit_rate", "> 35%", cache_hit_rate, cache_hit_rate < self.targets["cache_hit_rate"]
            ),
            "retry_storm_rate": SLOResult(
                "retry_storm_rate", "< 3%", retry_storm_rate, retry_storm_rate > self.targets["retry_storm_rate"]
            ),
            "margin_floor": SLOResult(
                "margin_floor", "> 25%", margin_floor, margin_floor < self.targets["margin_floor"]
            ),
            "provider_saturation": SLOResult(
                "provider_saturation", "< 80%", provider_saturation, provider_saturation > self.targets["provider_saturation"]
            ),
            "premium_escalation": SLOResult(
                "premium_escalation", "< 15%", premium_escalation, premium_escalation > self.targets["premium_escalation"]
            ),
            "replay_regression": SLOResult(
                "replay_regression", "< 5%", replay_regression, replay_regression > self.targets["replay_regression"]
            ),
        }
        return results

    async def enforce_runtime_state(self, slos: Dict[str, SLOResult]) -> RuntimeState:
        """
        Derive FSM parameters from SLO violations and evaluate transition.
        """
        # Count critical violations
        violations = [r for r in slos.values() if r.violated]
        violation_count = len(violations)

        # Mappings of SLO violations to FSM evaluation parameters:
        degraded_count = 0
        error_rate = 0.0
        concurrency_pct = 0.0
        primary_frozen = 0
        margin = 0.5

        # 1. Latency & Saturation SLOs map to degraded provider / concurrency pressure
        if slos["p95_latency_ms"].violated or slos["provider_saturation"].violated:
            degraded_count = 1
            concurrency_pct = 0.80

        # 2. Retry storm and regression SLOs map to high error rates
        if slos["retry_storm_rate"].violated or slos["replay_regression"].violated:
            error_rate = 0.20

        # 3. Margin SLO maps to low margins / emergency triggers
        if slos["margin_floor"].violated:
            margin = slos["margin_floor"].actual
            if margin < 0:
                primary_frozen = 3  # Force emergency trigger

        sm = get_state_machine()
        next_state = await sm.evaluate(
            degraded_provider_count=degraded_count,
            error_rate=error_rate,
            concurrency_pct=concurrency_pct,
            primary_providers_frozen=primary_frozen,
            global_margin=margin,
        )

        if violation_count > 0:
            logger.warning(
                "SLO violation triggered FSM check. Violations=%s State=%s",
                [v.metric for v in violations],
                next_state.value
            )

        return next_state

_enforcer_instance: Optional[SLOEnforcer] = None

def get_slo_enforcer() -> SLOEnforcer:
    global _enforcer_instance
    if _enforcer_instance is None:
        _enforcer_instance = SLOEnforcer()
    return _enforcer_instance
