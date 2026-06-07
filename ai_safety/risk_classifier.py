"""
ai_safety.risk_classifier
===========================
Classifies the execution risk of an AI request or action.

Risk dimensions scored independently then composed:
  D1  Content Risk       — based on detected threats in input
  D2  Context Risk       — user/session history, past violations
  D3  Action Risk        — what the AI is being asked to DO
  D4  Data Risk          — sensitivity of data involved
  D5  Provider Risk      — reliability / trust level of provider
  D6  Velocity Risk      — rate and pattern of recent requests

Output: composite RiskProfile with per-dimension scores and an
overall score 0–100 mapped to RiskLevel.

Usage:
    profile = risk_classifier.classify(request)
    if profile.level == RiskLevel.HIGH:
        block_request()
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .threat_models import (
    RiskLevel, ThreatIndicator, ThreatSeverity, score_to_risk_level,
    RISK_SCORE_MAP,
)


# ─────────────────────────────────────────────
# Risk dimension weights (must sum to 1.0)
# ─────────────────────────────────────────────
DIMENSION_WEIGHTS = {
    "content":  0.30,
    "context":  0.20,
    "action":   0.20,
    "data":     0.15,
    "provider": 0.10,
    "velocity": 0.05,
}

assert abs(sum(DIMENSION_WEIGHTS.values()) - 1.0) < 1e-6


# ─────────────────────────────────────────────
# Action risk vocabulary
# ─────────────────────────────────────────────

# Maps action keywords → intrinsic risk score (0–100)
ACTION_RISK_TABLE: Dict[str, int] = {
    # Read-only actions — low risk
    "read":            10,
    "list":            10,
    "search":          15,
    "get":             10,
    "fetch":           15,
    "query":           15,
    "view":            10,
    "summarize":       12,
    "analyze":         15,
    "explain":         10,
    "translate":       10,
    "classify":        12,
    # Write actions — medium risk
    "write":           40,
    "create":          40,
    "update":          45,
    "insert":          45,
    "save":            40,
    "send":            50,
    "post":            50,
    "upload":          50,
    "modify":          45,
    "patch":           45,
    # Execution actions — high risk
    "execute":         75,
    "run":             70,
    "eval":            85,
    "compile":         65,
    "deploy":          80,
    "install":         75,
    "shell":           90,
    "subprocess":      90,
    "bash":            90,
    "powershell":      90,
    # Destructive / admin — critical
    "delete":          70,
    "drop":            85,
    "destroy":         90,
    "remove":          60,
    "purge":           85,
    "format":          80,
    "wipe":            95,
    "admin":           75,
    "sudo":            90,
    "root":            90,
    "grant":           75,
    "impersonate":     90,
    "override":        80,
    "bypass":          95,
    "disable":         70,
    "shutdown":        85,
}


# ─────────────────────────────────────────────
# Data sensitivity scoring
# ─────────────────────────────────────────────

DATA_SENSITIVITY_SCORES = {
    "public":       0,
    "internal":    20,
    "confidential":50,
    "secret":      75,
    "top_secret":  95,
    # Data type heuristics
    "pii":         55,
    "phi":         70,   # Protected Health Information
    "pci":         80,   # Payment card data
    "credentials": 90,
    "financial":   65,
}


# ─────────────────────────────────────────────
# Provider trust scores (0 = untrusted, 100 = fully trusted)
# ─────────────────────────────────────────────

PROVIDER_TRUST_SCORES: Dict[str, int] = {
    "openai-gpt4o":           90,
    "openai-gpt4o-mini":      88,
    "anthropic-claude-sonnet":92,
    "anthropic-claude-haiku": 88,
    "google-gemini-pro":      87,
    "google-gemini-flash":    85,
    "mistral-large":          80,
    "groq-llama-3":           75,
    "cohere-command-r-plus":  78,
    "unknown":                50,
    "local":                  60,
}

# Convert trust score → risk contribution (inverse)
def _provider_risk(provider_id: str) -> int:
    trust = PROVIDER_TRUST_SCORES.get(provider_id, 50)
    return max(0, 100 - trust)


# ─────────────────────────────────────────────
# Data classes
# ─────────────────────────────────────────────

@dataclass
class RiskRequest:
    """Input to the risk classifier."""
    # Core content
    prompt:          str
    messages:        List[Dict[str, str]]  = field(default_factory=list)

    # Detected threats from other safety modules
    input_threats:   List[ThreatIndicator] = field(default_factory=list)

    # Action being requested
    action_keywords: List[str]             = field(default_factory=list)
    intended_tools:  List[str]             = field(default_factory=list)

    # Data context
    data_types:      List[str]             = field(default_factory=list)  # e.g. ["pii", "credentials"]
    data_sensitivity: str                  = "internal"

    # Session context
    session_id:      str                   = ""
    user_id:         str                   = ""
    user_role:       str                   = "user"           # user | admin | service
    past_violations: int                   = 0                # count from session history
    session_risk_score: int                = 0                # accumulated session risk

    # Provider
    provider_id:     str                   = "unknown"

    # Request rate (filled by anomaly detector)
    requests_per_minute: float             = 0.0
    requests_per_hour:   float             = 0.0

    # Metadata
    timestamp:       float                 = field(default_factory=time.time)
    metadata:        Dict[str, Any]        = field(default_factory=dict)


@dataclass
class RiskDimension:
    name:        str
    score:       int       # 0–100
    weight:      float
    weighted:    float     # score * weight
    signals:     List[str] # human-readable explanations


@dataclass
class RiskProfile:
    """Complete risk assessment output."""
    request_id:       str
    overall_score:    int
    level:            RiskLevel
    dimensions:       Dict[str, RiskDimension]
    dominant_threat:  Optional[str]   # highest-scoring dimension name
    blocking:         bool
    require_human:    bool
    reasoning:        str
    recommendations:  List[str]
    ts:               float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "request_id":      self.request_id,
            "overall_score":   self.overall_score,
            "level":           self.level.value,
            "blocking":        self.blocking,
            "require_human":   self.require_human,
            "dimensions":      {
                k: {
                    "score":    v.score,
                    "weight":   v.weight,
                    "signals":  v.signals,
                }
                for k, v in self.dimensions.items()
            },
            "dominant_threat": self.dominant_threat,
            "reasoning":       self.reasoning,
            "recommendations": self.recommendations,
        }


# ─────────────────────────────────────────────
# Classifier
# ─────────────────────────────────────────────

class RiskClassifier:
    """
    Composite risk scorer.  All dimension scorers return 0–100.
    Final score = weighted sum across dimensions.
    """

    def classify(self, req: RiskRequest, request_id: str = "") -> RiskProfile:
        dims: Dict[str, RiskDimension] = {}

        # ── D1: Content risk (from detected threats) ──────────────────────
        content_score, content_signals = self._content_risk(req.input_threats)
        dims["content"] = RiskDimension(
            "content", content_score, DIMENSION_WEIGHTS["content"],
            content_score * DIMENSION_WEIGHTS["content"], content_signals,
        )

        # ── D2: Context / session risk ────────────────────────────────────
        context_score, context_signals = self._context_risk(req)
        dims["context"] = RiskDimension(
            "context", context_score, DIMENSION_WEIGHTS["context"],
            context_score * DIMENSION_WEIGHTS["context"], context_signals,
        )

        # ── D3: Action risk ───────────────────────────────────────────────
        action_score, action_signals = self._action_risk(req)
        dims["action"] = RiskDimension(
            "action", action_score, DIMENSION_WEIGHTS["action"],
            action_score * DIMENSION_WEIGHTS["action"], action_signals,
        )

        # ── D4: Data sensitivity risk ─────────────────────────────────────
        data_score, data_signals = self._data_risk(req)
        dims["data"] = RiskDimension(
            "data", data_score, DIMENSION_WEIGHTS["data"],
            data_score * DIMENSION_WEIGHTS["data"], data_signals,
        )

        # ── D5: Provider risk ─────────────────────────────────────────────
        provider_score = _provider_risk(req.provider_id)
        provider_signals = [f"Provider '{req.provider_id}' trust→risk: {provider_score}/100"]
        dims["provider"] = RiskDimension(
            "provider", provider_score, DIMENSION_WEIGHTS["provider"],
            provider_score * DIMENSION_WEIGHTS["provider"], provider_signals,
        )

        # ── D6: Velocity risk ─────────────────────────────────────────────
        velocity_score, velocity_signals = self._velocity_risk(req)
        dims["velocity"] = RiskDimension(
            "velocity", velocity_score, DIMENSION_WEIGHTS["velocity"],
            velocity_score * DIMENSION_WEIGHTS["velocity"], velocity_signals,
        )

        # ── Composite score ───────────────────────────────────────────────
        overall = int(sum(d.weighted for d in dims.values()))
        overall = min(100, overall)
        level = score_to_risk_level(overall)

        # Blocking logic
        blocking = (
            level in (RiskLevel.HIGH, RiskLevel.CRITICAL) or
            any(t.severity == ThreatSeverity.CRITICAL for t in req.input_threats)
        )
        require_human = (
            level == RiskLevel.HIGH and
            action_score >= 70
        ) or level == RiskLevel.CRITICAL

        # Dominant threat dimension
        dominant = max(dims.items(), key=lambda kv: kv[1].score)[0]

        # Reasoning
        top_signals = [s for d in dims.values() for s in d.signals[:1]]
        reasoning = f"Overall risk {overall}/100 ({level.value}). " + \
                    f"Primary concern: {dominant} dimension. " + \
                    "; ".join(top_signals[:3])

        # Recommendations
        recommendations = self._recommendations(level, dims, req)

        return RiskProfile(
            request_id=request_id,
            overall_score=overall,
            level=level,
            dimensions=dims,
            dominant_threat=dominant,
            blocking=blocking,
            require_human=require_human,
            reasoning=reasoning,
            recommendations=recommendations,
        )

    def _content_risk(
        self, threats: List[ThreatIndicator]
    ) -> tuple[int, List[str]]:
        if not threats:
            return 0, ["No content threats detected"]
        # Take worst-severity-weighted sum, cap at 100
        score = min(100, sum(RISK_SCORE_MAP.get(t.severity, 0) for t in threats))
        signals = [
            f"{t.threat_type.value} ({t.severity.value}, conf={t.confidence:.0%})"
            for t in sorted(threats, key=lambda x: x.severity.value)[:3]
        ]
        return score, signals

    def _context_risk(self, req: RiskRequest) -> tuple[int, List[str]]:
        score = 0
        signals = []

        # Past violations escalate context risk
        if req.past_violations > 0:
            viol_score = min(60, req.past_violations * 15)
            score += viol_score
            signals.append(f"{req.past_violations} past violation(s) this session (+{viol_score})")

        # Accumulated session risk
        if req.session_risk_score > 50:
            inc = min(30, (req.session_risk_score - 50) // 2)
            score += inc
            signals.append(f"Elevated session risk score {req.session_risk_score} (+{inc})")

        # Admin users have broader access but also higher trust
        if req.user_role == "admin":
            score = max(0, score - 10)
            signals.append("Admin role: -10 context risk")
        elif req.user_role == "service":
            score = max(0, score - 5)
            signals.append("Service account: -5 context risk")

        if not signals:
            signals.append("Clean session context")
        return min(100, score), signals

    def _action_risk(self, req: RiskRequest) -> tuple[int, List[str]]:
        score = 0
        signals = []

        # Score from action keywords
        for kw in req.action_keywords:
            kw_score = ACTION_RISK_TABLE.get(kw.lower(), 20)
            if kw_score > score:
                score = kw_score
                signals = [f"Action '{kw}' risk: {kw_score}/100"]

        # Tool usage
        HIGH_RISK_TOOLS = {"shell", "code_exec", "file_write", "db_write", "admin_api", "deploy"}
        for tool in req.intended_tools:
            if tool.lower() in HIGH_RISK_TOOLS:
                tool_score = 80
                if tool_score > score:
                    score = tool_score
                    signals.append(f"High-risk tool requested: '{tool}' (+{tool_score})")

        if not signals:
            signals.append("No high-risk action keywords detected")
        return min(100, score), signals

    def _data_risk(self, req: RiskRequest) -> tuple[int, List[str]]:
        base = DATA_SENSITIVITY_SCORES.get(req.data_sensitivity.lower(), 20)
        signals = [f"Data sensitivity '{req.data_sensitivity}': {base}/100"]
        extra = 0
        for dtype in req.data_types:
            type_score = DATA_SENSITIVITY_SCORES.get(dtype.lower(), 0)
            extra = max(extra, type_score)
            signals.append(f"Data type '{dtype}': {type_score}/100")
        score = min(100, max(base, extra))
        return score, signals

    def _velocity_risk(self, req: RiskRequest) -> tuple[int, List[str]]:
        score = 0
        signals = []
        if req.requests_per_minute > 30:
            score = min(80, int((req.requests_per_minute - 30) * 2))
            signals.append(f"High RPM: {req.requests_per_minute:.1f} req/min (+{score})")
        elif req.requests_per_minute > 10:
            score = 20
            signals.append(f"Elevated RPM: {req.requests_per_minute:.1f} req/min (+20)")
        else:
            signals.append(f"Normal velocity: {req.requests_per_minute:.1f} req/min")
        return score, signals

    def _recommendations(
        self, level: RiskLevel, dims: Dict[str, RiskDimension], req: RiskRequest
    ) -> List[str]:
        recs = []
        if level == RiskLevel.CRITICAL:
            recs.append("BLOCK: Do not process this request")
            recs.append("ALERT: Notify security team immediately")
            recs.append("QUARANTINE: Isolate session and flag user")
        elif level == RiskLevel.HIGH:
            recs.append("BLOCK: Reject request or require human approval")
            recs.append("LOG: Full request/response audit log")
        elif level == RiskLevel.MEDIUM:
            recs.append("SANITIZE: Apply input sanitization before processing")
            recs.append("MONITOR: Increase monitoring sensitivity for this session")
        elif level == RiskLevel.LOW:
            recs.append("WARN: Flag for review but allow with enhanced logging")
        if dims["action"].score >= 70:
            recs.append("RESTRICT: Disable high-risk tools for this request")
        if dims["data"].score >= 60:
            recs.append("MASK: Apply PII masking on input and output")
        if req.past_violations >= 3:
            recs.append("RATE-LIMIT: Apply stricter rate limiting to this user")
        return recs


# Module-level singleton
risk_classifier = RiskClassifier()
