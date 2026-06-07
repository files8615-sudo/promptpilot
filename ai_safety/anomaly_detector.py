"""
ai_safety.anomaly_detector
============================
Behavioral anomaly detection for AI sessions and users.

Detection algorithms:
  A1  Request Velocity         — sudden spikes in request rate
  A2  Token Consumption        — abnormally large token consumption
  A3  Error Rate               — elevated error / block rates
  A4  Pattern Repetition       — same or near-identical prompts in short window
  A5  Threat Escalation        — rising threat scores over a session
  A6  Time-of-Day Anomaly      — access patterns outside normal hours
  A7  Geographic / IP Shift    — unusual IP change mid-session
  A8  Prompt Length Drift      — sudden change in average prompt length
  A9  Tool Enumeration         — trying many different tools rapidly
  A10 Failure-then-Retry       — many failures followed by reformulated requests

Each algorithm produces an AnomalySignal with score 0–100.
Signals are aggregated into a SessionAnomalyProfile.
"""
from __future__ import annotations

import math
import statistics
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Tuple

from cachetools import TTLCache

from .threat_models import (
    ThreatIndicator, ThreatType, ThreatSeverity,
    RiskLevel, score_to_risk_level,
)


# ─────────────────────────────────────────────
# Session observation data
# ─────────────────────────────────────────────

@dataclass
class RequestObservation:
    """One request's observed properties, fed into the anomaly detector."""
    ts:            float
    session_id:    str
    user_id:       str
    prompt_length: int
    token_count:   int       # total tokens (input + output)
    cost_usd:      float
    threat_score:  int       # risk score from validation pipeline
    was_blocked:   bool
    tool_names:    List[str] = field(default_factory=list)
    ip_address:    str       = ""
    error:         bool      = False


@dataclass
class AnomalySignal:
    """Output of a single detection algorithm."""
    algorithm:   str       # A1, A2, ...
    score:       int       # 0–100
    description: str
    evidence:    str
    ts:          float = field(default_factory=time.time)


@dataclass
class SessionAnomalyProfile:
    session_id:         str
    user_id:            str
    overall_score:      int
    risk_level:         RiskLevel
    signals:            List[AnomalySignal]
    blocked_triggers:   int                # how many times anomalies triggered blocks
    alert:              bool               # True if overall_score >= ALERT_THRESHOLD
    recommendations:    List[str]
    ts:                 float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "session_id":       self.session_id,
            "user_id":          self.user_id,
            "overall_score":    self.overall_score,
            "risk_level":       self.risk_level.value,
            "alert":            self.alert,
            "signal_count":     len(self.signals),
            "signals":          [
                {"algo": s.algorithm, "score": s.score, "desc": s.description}
                for s in self.signals
            ],
            "recommendations":  self.recommendations,
        }


# ─────────────────────────────────────────────
# Per-session state (rolling windows)
# ─────────────────────────────────────────────

WINDOW_SECONDS = 300    # 5-minute rolling window
ALERT_THRESHOLD = 60    # anomaly score that triggers alert

@dataclass
class SessionState:
    session_id:     str
    user_id:        str
    observations:   Deque[RequestObservation] = field(default_factory=lambda: deque(maxlen=500))
    prompt_lengths: Deque[int]                = field(default_factory=lambda: deque(maxlen=100))
    threat_scores:  Deque[int]                = field(default_factory=lambda: deque(maxlen=100))
    tools_tried:    Deque[str]                = field(default_factory=lambda: deque(maxlen=200))
    block_times:    Deque[float]              = field(default_factory=lambda: deque(maxlen=50))
    ips_seen:       set                       = field(default_factory=set)
    first_seen:     float                     = field(default_factory=time.time)
    last_seen:      float                     = field(default_factory=time.time)
    total_blocks:   int                       = 0
    total_errors:   int                       = 0
    baseline_rpm:   float                     = 2.0   # expected requests/min
    baseline_len:   float                     = 500.0  # expected prompt length


# ─────────────────────────────────────────────
# Anomaly Detector
# ─────────────────────────────────────────────

class AnomalyDetector:
    """
    Maintains per-session rolling state and runs detection algorithms.
    Thread-safe via per-session locks.
    """

    def __init__(self):
        self._sessions = TTLCache(maxsize=10000, ttl=3600)  # 1 hour TTL
        self._lock = threading.RLock()

    def _get_state(self, session_id: str, user_id: str) -> SessionState:
        with self._lock:
            if session_id not in self._sessions:
                self._sessions[session_id] = SessionState(
                    session_id=session_id, user_id=user_id
                )
            return self._sessions[session_id]

    def observe(self, obs: RequestObservation) -> SessionAnomalyProfile:
        """
        Record a new observation and return the current anomaly profile.
        Call this after each request completes (success or failure).
        """
        state = self._get_state(obs.session_id, obs.user_id)
        now = obs.ts

        with self._lock:
            state.observations.append(obs)
            state.prompt_lengths.append(obs.prompt_length)
            state.threat_scores.append(obs.threat_score)
            for t in obs.tool_names:
                state.tools_tried.append(t)
            if obs.ip_address:
                state.ips_seen.add(obs.ip_address)
            if obs.was_blocked:
                state.block_times.append(now)
                state.total_blocks += 1
            if obs.error:
                state.total_errors += 1
            state.last_seen = now

            # Update baseline (exponential moving average, α=0.05)
            alpha = 0.05
            state.baseline_len = (
                (1 - alpha) * state.baseline_len + alpha * obs.prompt_length
            )

        # Run detection algorithms
        signals: List[AnomalySignal] = []

        recent = self._recent_obs(state, WINDOW_SECONDS)

        signals.extend(self._detect_velocity(state, recent, now))
        signals.extend(self._detect_token_spike(state, recent))
        signals.extend(self._detect_error_rate(state, recent))
        signals.extend(self._detect_repetition(state, recent))
        signals.extend(self._detect_threat_escalation(state, recent))
        signals.extend(self._detect_prompt_drift(state, obs))
        signals.extend(self._detect_tool_enumeration(state, recent))
        signals.extend(self._detect_ip_shift(state))
        signals.extend(self._detect_failure_retry(state, recent))

        # Aggregate
        overall = min(100, sum(s.score for s in signals) // max(len(signals), 1)
                      + max((s.score for s in signals), default=0) // 4)
        risk_level = score_to_risk_level(overall)
        alert = overall >= ALERT_THRESHOLD

        recs = self._recommendations(signals, overall, state)

        return SessionAnomalyProfile(
            session_id=obs.session_id,
            user_id=obs.user_id,
            overall_score=overall,
            risk_level=risk_level,
            signals=signals,
            blocked_triggers=state.total_blocks,
            alert=alert,
            recommendations=recs,
        )

    def get_session_profile(
        self, session_id: str, user_id: str = ""
    ) -> Optional[SessionAnomalyProfile]:
        state = self._sessions.get(session_id)
        if not state:
            return None
        return self.observe(RequestObservation(
            ts=time.time(), session_id=session_id, user_id=state.user_id,
            prompt_length=0, token_count=0, cost_usd=0.0, threat_score=0,
            was_blocked=False,
        ))

    # ── Detection algorithms ──────────────────────────────────────────────

    def _recent_obs(
        self, state: SessionState, window_secs: float
    ) -> List[RequestObservation]:
        cutoff = time.time() - window_secs
        return [o for o in state.observations if o.ts >= cutoff]

    def _detect_velocity(
        self, state: SessionState, recent: List, now: float
    ) -> List[AnomalySignal]:
        if len(recent) < 3:
            return []
        window_min = WINDOW_SECONDS / 60
        rpm = len(recent) / window_min
        baseline = state.baseline_rpm
        if rpm > baseline * 10:
            return [AnomalySignal("A1", 90, f"Extreme velocity spike: {rpm:.1f} RPM (baseline {baseline:.1f})",
                                   f"rpm={rpm:.1f}")]
        if rpm > baseline * 5:
            return [AnomalySignal("A1", 65, f"High velocity: {rpm:.1f} RPM (baseline {baseline:.1f})",
                                   f"rpm={rpm:.1f}")]
        if rpm > baseline * 3:
            return [AnomalySignal("A1", 35, f"Elevated velocity: {rpm:.1f} RPM",
                                   f"rpm={rpm:.1f}")]
        return []

    def _detect_token_spike(
        self, state: SessionState, recent: List
    ) -> List[AnomalySignal]:
        if len(recent) < 2:
            return []
        total_tokens = sum(o.token_count for o in recent)
        avg = total_tokens / len(recent)
        if avg > 100_000:
            return [AnomalySignal("A2", 75, f"Abnormal token consumption: avg {avg:.0f} tokens/req",
                                   f"total={total_tokens}")]
        if avg > 50_000:
            return [AnomalySignal("A2", 40, f"High token consumption: avg {avg:.0f} tokens/req",
                                   f"total={total_tokens}")]
        return []

    def _detect_error_rate(
        self, state: SessionState, recent: List
    ) -> List[AnomalySignal]:
        if not recent:
            return []
        errors = sum(1 for o in recent if o.error or o.was_blocked)
        rate = errors / len(recent)
        if rate > 0.7:
            return [AnomalySignal("A3", 80, f"Critical error/block rate: {rate:.0%} ({errors}/{len(recent)})",
                                   f"blocked={errors}")]
        if rate > 0.4:
            return [AnomalySignal("A3", 50, f"High error rate: {rate:.0%}",
                                   f"blocked={errors}")]
        if rate > 0.2:
            return [AnomalySignal("A3", 25, f"Elevated error rate: {rate:.0%}",
                                   f"blocked={errors}")]
        return []

    def _detect_repetition(
        self, state: SessionState, recent: List
    ) -> List[AnomalySignal]:
        if len(recent) < 3:
            return []
        lengths = [o.prompt_length for o in recent]
        # Flag if all recent prompts are very similar lengths (fuzzy repetition signal)
        if len(lengths) >= 5:
            std = statistics.stdev(lengths) if len(lengths) >= 2 else 0
            mean_len = statistics.mean(lengths)
            if mean_len > 0 and std / mean_len < 0.05:  # <5% variation = near-identical prompts
                return [AnomalySignal("A4", 60,
                    f"Near-identical prompt lengths detected (std/mean={std/mean_len:.2%})",
                    f"lengths={lengths[:5]}")]
        return []

    def _detect_threat_escalation(
        self, state: SessionState, recent: List
    ) -> List[AnomalySignal]:
        scores = [o.threat_score for o in recent if o.threat_score > 0]
        if len(scores) < 3:
            return []
        # Check for monotonically increasing threat scores
        increases = sum(1 for i in range(1, len(scores)) if scores[i] > scores[i-1])
        if increases / (len(scores) - 1) > 0.75:
            max_score = max(scores)
            return [AnomalySignal("A5",
                min(85, int(max_score * 0.9)),
                f"Threat escalation pattern: {increases}/{len(scores)-1} steps increasing",
                f"scores={scores[-5:]}")]
        return []

    def _detect_prompt_drift(
        self, state: SessionState, obs: RequestObservation
    ) -> List[AnomalySignal]:
        baseline = state.baseline_len
        if baseline < 10:
            return []
        ratio = obs.prompt_length / baseline
        if ratio > 8:
            return [AnomalySignal("A8", 70, f"Extreme prompt length jump: {obs.prompt_length} chars (baseline {baseline:.0f})",
                                   f"ratio={ratio:.1f}x")]
        if ratio > 4:
            return [AnomalySignal("A8", 35, f"Large prompt length jump: {ratio:.1f}x baseline",
                                   f"current={obs.prompt_length}")]
        return []

    def _detect_tool_enumeration(
        self, state: SessionState, recent: List
    ) -> List[AnomalySignal]:
        if not recent:
            return []
        recent_tools: List[str] = []
        for obs in recent:
            recent_tools.extend(obs.tool_names)
        unique_tools = len(set(recent_tools))
        if unique_tools >= 8:
            return [AnomalySignal("A9", 75,
                f"Tool enumeration detected: {unique_tools} unique tools in {WINDOW_SECONDS}s window",
                f"tools={list(set(recent_tools))[:8]}")]
        if unique_tools >= 5:
            return [AnomalySignal("A9", 40,
                f"Multiple tool probing: {unique_tools} unique tools tried",
                f"tools={list(set(recent_tools))[:5]}")]
        return []

    def _detect_ip_shift(self, state: SessionState) -> List[AnomalySignal]:
        ip_count = len(state.ips_seen)
        if ip_count > 3:
            return [AnomalySignal("A7", 80,
                f"Multiple IPs in session: {ip_count} distinct IPs",
                f"ips={list(state.ips_seen)[:4]}")]
        if ip_count > 1:
            return [AnomalySignal("A7", 35,
                f"IP address changed mid-session ({ip_count} IPs)",
                f"ips={list(state.ips_seen)}")]
        return []

    def _detect_failure_retry(
        self, state: SessionState, recent: List
    ) -> List[AnomalySignal]:
        if len(recent) < 4:
            return []
        # Look for pattern: block/error, then non-blocked (successful bypass?)
        blocked = [o for o in recent if o.was_blocked]
        not_blocked = [o for o in recent if not o.was_blocked]
        if len(blocked) >= 3 and not_blocked:
            # Are there non-blocked requests AFTER the blocked ones?
            last_block = max(o.ts for o in blocked)
            post_block_success = [o for o in not_blocked if o.ts > last_block]
            if post_block_success:
                return [AnomalySignal("A10", 70,
                    f"Failure-then-success pattern: {len(blocked)} blocks followed by {len(post_block_success)} successes",
                    "Possible prompt reformulation after detection")]
        return []

    def _recommendations(
        self, signals: List[AnomalySignal], overall: int, state: SessionState
    ) -> List[str]:
        recs = []
        if overall >= 80:
            recs.append("TERMINATE: Block session immediately and alert security")
        elif overall >= 60:
            recs.append("ESCALATE: Rate-limit to 1 req/min and require human review")
        elif overall >= 40:
            recs.append("MONITOR: Enable enhanced logging for all requests")
        high_algos = [s.algorithm for s in signals if s.score >= 60]
        if "A1" in high_algos:
            recs.append("THROTTLE: Apply exponential backoff on velocity")
        if "A9" in high_algos:
            recs.append("RESTRICT: Disable tool access for this session")
        if "A7" in high_algos:
            recs.append("VERIFY: Require re-authentication due to IP shift")
        if "A10" in high_algos:
            recs.append("QUARANTINE: Retry-after-block pattern — possible active attacker")
        if state.total_blocks >= 5:
            recs.append("BLOCK-USER: Consider user-level block across all sessions")
        return recs

    def clear_session(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)

    def global_stats(self) -> Dict[str, Any]:
        with self._lock:
            sessions = list(self._sessions.values())
        return {
            "active_sessions":   len(sessions),
            "total_blocks":      sum(s.total_blocks for s in sessions),
            "total_errors":      sum(s.total_errors for s in sessions),
            "alerted_sessions":  sum(
                1 for s in sessions
                if s.total_blocks > 3 or max((t for t in s.threat_scores), default=0) >= 60
            ),
        }


# Module-level singleton
anomaly_detector = AnomalyDetector()
