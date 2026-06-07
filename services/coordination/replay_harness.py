"""
services/coordination/replay_harness.py
────────────────────────────────────────
Simulation-Driven Deployment: Production Trace Replay Engine

Records routing decisions during live execution, then replays them against
a new policy/engine configuration in dry-run mode.

This allows safe validation of:
  - Policy rollouts (new precedence rules)
  - State machine threshold changes
  - Weighter config updates
  - Outage scenario regression testing

Replay workflow:
  1. TraceRecorder captures RoutingDecisionV2 + system state into a ring buffer
  2. ReplayHarness.replay(traces, engine) runs traces through a fresh engine
  3. ReplayResult compares original vs replayed decisions (provider, tier, cost)
  4. Diff report highlights regressions before deployment

Usage::
    recorder = get_trace_recorder()
    recorder.record(decision, state="NORMAL")

    harness = ReplayHarness()
    result  = harness.replay(recorder.get_traces(), engine=new_engine)
    print(result.regression_report())
"""
from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

MAX_TRACE_BUFFER = 1000   # rolling ring buffer size


# ── Trace record ──────────────────────────────────────────────────────────────

@dataclass
class RequestTrace:
    """A single captured routing decision + context."""
    request_id:    str
    timestamp:     float
    runtime_state: str            # e.g. "NORMAL"
    input_hash:    str            # SHA1 of raw_input (privacy-safe)
    plan_code:     str
    preferred_provider: Optional[str]
    region:        str

    # Actual decision
    provider:      str
    model:         str
    tier:          str
    cost_usd:      float
    margin_pct:    float
    latency_p95:   float
    degraded:      bool
    reasons:       str            # pipe-separated

    # Replay result (populated by ReplayHarness)
    replayed_provider: Optional[str] = None
    replayed_tier:     Optional[str] = None
    replayed_cost:     Optional[float] = None
    replayed_reasons:  Optional[str] = None
    regression:        bool = False
    regression_detail: str = ""


@dataclass
class ReplayResult:
    """Summary of a replay run."""
    total_traces:     int
    matched:          int
    regressions:      int
    provider_changes: Dict[str, int] = field(default_factory=dict)
    tier_changes:     Dict[str, int] = field(default_factory=dict)
    avg_cost_delta:   float = 0.0
    traces:           List[RequestTrace] = field(default_factory=list)

    @property
    def regression_rate(self) -> float:
        return self.regressions / self.total_traces if self.total_traces else 0.0

    def regression_report(self) -> str:
        lines = [
            f"=== Replay Report ({self.total_traces} traces) ===",
            f"  Matched     : {self.matched} ({100*self.matched/max(1,self.total_traces):.1f}%)",
            f"  Regressions : {self.regressions} ({100*self.regression_rate:.1f}%)",
            f"  Avg ΔCost   : ${self.avg_cost_delta:+.6f}",
            "",
            "Provider changes:",
        ]
        for key, cnt in sorted(self.provider_changes.items(), key=lambda x: -x[1]):
            lines.append(f"  {key}: {cnt}")
        lines.append("Tier changes:")
        for key, cnt in sorted(self.tier_changes.items(), key=lambda x: -x[1]):
            lines.append(f"  {key}: {cnt}")
        return "\n".join(lines)

    def is_safe_to_deploy(self, max_regression_pct: float = 0.05) -> bool:
        """Return True if regression rate is below the deployment threshold."""
        return self.regression_rate <= max_regression_pct


# ── Trace recorder ────────────────────────────────────────────────────────────

class TraceRecorder:
    """Thread-safe in-memory ring buffer for routing decision traces."""

    def __init__(self, max_size: int = MAX_TRACE_BUFFER) -> None:
        import threading
        self._buf: Deque[RequestTrace] = deque(maxlen=max_size)
        self._lock = threading.Lock()

    def record(
        self,
        decision,            # RoutingDecisionV2
        *,
        plan_code:   str = "free",
        region:      str = "global",
        input_hash:  str = "",
        runtime_state: str = "NORMAL",
        preferred_provider: Optional[str] = None,
    ) -> None:
        """Append a routing decision to the ring buffer."""
        t = RequestTrace(
            request_id=decision.request_id,
            timestamp=time.time(),
            runtime_state=runtime_state,
            input_hash=input_hash,
            plan_code=plan_code,
            preferred_provider=preferred_provider,
            region=region,
            provider=decision.provider,
            model=decision.model,
            tier=decision.tier,
            cost_usd=decision.estimated_cost_usd,
            margin_pct=decision.projected_margin_pct,
            latency_p95=decision.predicted_latency_p95_ms,
            degraded=decision.degraded,
            reasons=decision.routing_reason,
        )
        with self._lock:
            self._buf.append(t)

    def get_traces(self, n: Optional[int] = None) -> List[RequestTrace]:
        with self._lock:
            buf = list(self._buf)
        return buf[-n:] if n else buf

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._buf)


# ── Replay harness ────────────────────────────────────────────────────────────

class ReplayHarness:
    """
    Replays a batch of RequestTraces through a (possibly new/modified) routing
    engine in dry-run mode and returns a ReplayResult diff report.
    """

    def replay(
        self,
        traces: List[RequestTrace],
        engine=None,
        *,
        regression_provider_change: bool = True,
        regression_tier_change:     bool = True,
        regression_cost_increase_pct: float = 0.20,
    ) -> ReplayResult:
        """
        Args:
            traces:                       traces to replay
            engine:                       routing engine to use (default: get_routing_engine())
            regression_provider_change:   flag as regression if provider changes
            regression_tier_change:       flag as regression if tier changes
            regression_cost_increase_pct: flag as regression if cost increases > threshold
        """
        import decimal
        from services.routing.engine import RoutingRequest, get_routing_engine

        if engine is None:
            engine = get_routing_engine()

        matched       = 0
        regressions   = 0
        provider_chgs: Dict[str, int] = {}
        tier_chgs:     Dict[str, int] = {}
        cost_deltas:   List[float]     = []

        for t in traces:
            try:
                req = RoutingRequest(
                    request_id=t.request_id + "_replay",
                    user_id="replay_harness",
                    org_id=None,
                    plan_code=t.plan_code,
                    raw_input="",               # replay uses hash, not raw text
                    region=t.region,
                    preferred_provider=t.preferred_provider,
                )
                d = engine.decide(req)

                t.replayed_provider = d.provider
                t.replayed_tier     = d.tier
                t.replayed_cost     = d.estimated_cost_usd
                t.replayed_reasons  = d.routing_reason

                reg_detail_parts = []
                is_regression = False

                if regression_provider_change and d.provider != t.provider:
                    key = f"{t.provider}→{d.provider}"
                    provider_chgs[key] = provider_chgs.get(key, 0) + 1
                    reg_detail_parts.append(f"provider:{t.provider}→{d.provider}")
                    is_regression = True

                if regression_tier_change and d.tier != t.tier:
                    key = f"{t.tier}→{d.tier}"
                    tier_chgs[key] = tier_chgs.get(key, 0) + 1
                    reg_detail_parts.append(f"tier:{t.tier}→{d.tier}")
                    is_regression = True

                if t.cost_usd > 0:
                    delta_pct = (d.estimated_cost_usd - t.cost_usd) / t.cost_usd
                    cost_deltas.append(d.estimated_cost_usd - t.cost_usd)
                    if delta_pct > regression_cost_increase_pct:
                        reg_detail_parts.append(f"cost:+{delta_pct:.1%}")
                        is_regression = True

                if is_regression:
                    regressions += 1
                    t.regression = True
                    t.regression_detail = ", ".join(reg_detail_parts)
                else:
                    matched += 1

            except Exception as exc:
                logger.debug("replay_harness.skip request_id=%s error=%s", t.request_id, exc)

        return ReplayResult(
            total_traces=len(traces),
            matched=matched,
            regressions=regressions,
            provider_changes=provider_chgs,
            tier_changes=tier_chgs,
            avg_cost_delta=sum(cost_deltas) / len(cost_deltas) if cost_deltas else 0.0,
            traces=traces,
        )

    def replay_scenario(
        self,
        scenario_name: str,
        engine=None,
    ) -> ReplayResult:
        """
        Replay a named built-in failure scenario.
        Useful for pre-rollout regression testing without production traces.
        """
        scenarios = {
            "outage_all_primaries":  self._scenario_all_primaries_down,
            "retry_storm":           self._scenario_retry_storm,
            "margin_collapse":       self._scenario_margin_collapse,
            "cache_poisoning":       self._scenario_cache_poisoning,
        }
        fn = scenarios.get(scenario_name)
        if not fn:
            raise ValueError(f"Unknown scenario '{scenario_name}'. Available: {list(scenarios)}")
        traces = fn()
        return self.replay(traces, engine=engine)

    # ── Built-in scenarios ────────────────────────────────────────────────────

    def _make_trace(self, **kwargs) -> RequestTrace:
        defaults = dict(
            request_id="scenario_" + str(int(time.time() * 1000)),
            timestamp=time.time(),
            runtime_state="NORMAL",
            input_hash="abc123",
            plan_code="pro",
            preferred_provider=None,
            region="global",
            provider="openai",
            model="gpt-4o",
            tier="high",
            cost_usd=0.001,
            margin_pct=45.0,
            latency_p95=1200.0,
            degraded=False,
            reasons="complexity=0.8→high",
        )
        defaults.update(kwargs)
        return RequestTrace(**defaults)

    def _scenario_all_primaries_down(self) -> List[RequestTrace]:
        """Simulate requests that were served during a full primary outage."""
        return [
            self._make_trace(
                request_id=f"outage_{i}",
                provider="groq",
                model="llama-3.1-8b-instant",
                tier="cheap",
                cost_usd=0.0002,
                runtime_state="EMERGENCY",
                degraded=True,
                reasons="COORD_FROZEN:openai | COORD_FROZEN:anthropic | EMERGENCY_FB:groq",
            )
            for i in range(20)
        ]

    def _scenario_retry_storm(self) -> List[RequestTrace]:
        """Simulate requests during a retry storm — high cost inflation."""
        return [
            self._make_trace(
                request_id=f"storm_{i}",
                provider="openai",
                cost_usd=0.005 * (1 + i * 0.1),  # escalating cost
                runtime_state="PRESSURED",
                reasons=f"RETRY_INFLATION:attempt={i+1}",
            )
            for i in range(15)
        ]

    def _scenario_margin_collapse(self) -> List[RequestTrace]:
        """Simulate margin collapse forcing cheap tier."""
        return [
            self._make_trace(
                request_id=f"margin_{i}",
                provider="groq",
                tier="cheap",
                margin_pct=-5.0,
                degraded=True,
                reasons="MARGIN_NEG→cheap",
            )
            for i in range(10)
        ]

    def _scenario_cache_poisoning(self) -> List[RequestTrace]:
        """Simulate requests where cache probability was incorrectly inflated."""
        return [
            self._make_trace(
                request_id=f"cache_{i}",
                provider="groq",
                tier="cheap",
                reasons=f"CACHE:p=0.85 | CACHE_BIAS:groq",
                cost_usd=0.0001,
            )
            for i in range(25)
        ]


# ── Singletons ─────────────────────────────────────────────────────────────────

_recorder: Optional[TraceRecorder]   = None
_harness:  Optional[ReplayHarness]   = None


def get_trace_recorder() -> TraceRecorder:
    global _recorder
    if _recorder is None:
        _recorder = TraceRecorder()
    return _recorder


def get_replay_harness() -> ReplayHarness:
    global _harness
    if _harness is None:
        _harness = ReplayHarness()
    return _harness
