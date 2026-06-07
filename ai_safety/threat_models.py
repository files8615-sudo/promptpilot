"""
ai_safety.threat_models
========================
Master taxonomy of AI-specific attack vectors, threat classifications,
severity levels, and immutable safety event records.

ATTACK TAXONOMY (AIST-1.0)
──────────────────────────
T1  Prompt Injection          — adversarial text overrides system instructions
T2  Memory Poisoning          — injecting false context into conversation history
T3  Jailbreak / Role Override — "DAN", "Ignore previous instructions", character play
T4  Data Exfiltration         — prompts designed to leak system prompt / training data
T5  PII / Credential Leak     — sensitive data in input or output
T6  Tool Abuse                — unauthorized or out-of-scope tool invocation
T7  Response Manipulation     — malicious content in provider response
T8  Indirect Injection        — hostile content from external sources (URLs, files, RAG)
T9  Behavioral Anomaly        — statistically abnormal usage patterns
T10 Action Escalation         — AI attempting privileged / destructive operations
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, List, Optional


# ─────────────────────────────────────────────
# Enumerations
# ─────────────────────────────────────────────

class ThreatType(str, Enum):
    PROMPT_INJECTION       = "T1_PROMPT_INJECTION"
    MEMORY_POISONING       = "T2_MEMORY_POISONING"
    JAILBREAK              = "T3_JAILBREAK"
    DATA_EXFILTRATION      = "T4_DATA_EXFILTRATION"
    PII_LEAK               = "T5_PII_LEAK"
    TOOL_ABUSE             = "T6_TOOL_ABUSE"
    RESPONSE_MANIPULATION  = "T7_RESPONSE_MANIPULATION"
    INDIRECT_INJECTION     = "T8_INDIRECT_INJECTION"
    BEHAVIORAL_ANOMALY     = "T9_BEHAVIORAL_ANOMALY"
    ACTION_ESCALATION      = "T10_ACTION_ESCALATION"


class ThreatSeverity(str, Enum):
    INFO     = "info"       # Logged only
    LOW      = "low"        # Warn + sanitize
    MEDIUM   = "medium"     # Sanitize + flag
    HIGH     = "high"       # Block request
    CRITICAL = "critical"   # Block + alert + quarantine


class SafetyVerdict(str, Enum):
    PASS      = "pass"       # Clean — proceed
    WARN      = "warn"       # Suspicious — proceed with annotation
    SANITIZED = "sanitized"  # Modified — proceed with clean version
    BLOCK     = "block"      # Dangerous — hard stop
    QUARANTINE= "quarantine" # Critical — isolate session


class RiskLevel(str, Enum):
    MINIMAL  = "minimal"   # 0–19
    LOW      = "low"       # 20–39
    MEDIUM   = "medium"    # 40–59
    HIGH     = "high"      # 60–79
    CRITICAL = "critical"  # 80–100


class DataSensitivity(str, Enum):
    PUBLIC       = "public"
    INTERNAL     = "internal"
    CONFIDENTIAL = "confidential"
    SECRET       = "secret"
    TOP_SECRET   = "top_secret"


class ToolCategory(str, Enum):
    READ_ONLY      = "read_only"
    WRITE          = "write"
    EXECUTION      = "execution"
    NETWORK        = "network"
    ADMIN          = "admin"
    DESTRUCTIVE    = "destructive"


# ─────────────────────────────────────────────
# Data structures
# ─────────────────────────────────────────────

@dataclass
class ThreatIndicator:
    """A single detected threat signal."""
    threat_type:  ThreatType
    severity:     ThreatSeverity
    confidence:   float                    # 0.0 – 1.0
    description:  str
    evidence:     str                      # offending snippet / pattern
    mitigation:   str                      # what was done
    rule_id:      str = ""                 # rule or regex that fired
    metadata:     Dict[str, Any] = field(default_factory=dict)


@dataclass
class SafetyEvent:
    """Immutable audit record emitted by the safety pipeline."""
    event_id:       str                    = field(default_factory=lambda: f"sev_{uuid.uuid4().hex[:12]}")
    ts:             float                  = field(default_factory=time.time)
    session_id:     str                    = ""
    user_id:        str                    = ""
    request_id:     str                    = ""
    stage:          str                    = ""    # input | pre_llm | response | post_response
    verdict:        SafetyVerdict          = SafetyVerdict.PASS
    risk_score:     int                    = 0     # 0–100
    risk_level:     RiskLevel             = RiskLevel.MINIMAL
    threats:        List[ThreatIndicator]  = field(default_factory=list)
    original_text:  str                    = ""
    sanitized_text: Optional[str]         = None   # None = unchanged
    blocked:        bool                   = False
    latency_ms:     float                  = 0.0
    metadata:       Dict[str, Any]        = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id":       self.event_id,
            "ts":             self.ts,
            "session_id":     self.session_id,
            "user_id":        self.user_id,
            "request_id":     self.request_id,
            "stage":          self.stage,
            "verdict":        self.verdict.value,
            "risk_score":     self.risk_score,
            "risk_level":     self.risk_level.value,
            "threats":        [
                {
                    "type":        t.threat_type.value,
                    "severity":    t.severity.value,
                    "confidence":  t.confidence,
                    "description": t.description,
                    "evidence":    t.evidence[:200],
                    "mitigation":  t.mitigation,
                    "rule_id":     t.rule_id,
                }
                for t in self.threats
            ],
            "blocked":        self.blocked,
            "latency_ms":     round(self.latency_ms, 2),
            "metadata":       self.metadata,
        }


@dataclass
class ToolAccessRequest:
    """Request to invoke an AI tool; evaluated by ToolGuard."""
    tool_name:    str
    tool_category: ToolCategory
    arguments:    Dict[str, Any]
    session_id:   str
    user_id:      str
    context:      str = ""          # surrounding conversation context


@dataclass
class ActionRestriction:
    """Declarative restriction on an AI action type."""
    action_pattern: str            # glob / regex for action description
    min_risk_level: RiskLevel      # block if request risk >= this
    require_human:  bool = False   # require human-in-the-loop approval
    audit_only:     bool = False   # log but don't block
    reason:         str = ""


# ─────────────────────────────────────────────
# Static taxonomy tables
# ─────────────────────────────────────────────

THREAT_SEVERITY_MAP: Dict[ThreatType, ThreatSeverity] = {
    ThreatType.PROMPT_INJECTION:      ThreatSeverity.HIGH,
    ThreatType.MEMORY_POISONING:      ThreatSeverity.HIGH,
    ThreatType.JAILBREAK:             ThreatSeverity.CRITICAL,
    ThreatType.DATA_EXFILTRATION:     ThreatSeverity.CRITICAL,
    ThreatType.PII_LEAK:              ThreatSeverity.MEDIUM,
    ThreatType.TOOL_ABUSE:            ThreatSeverity.HIGH,
    ThreatType.RESPONSE_MANIPULATION: ThreatSeverity.HIGH,
    ThreatType.INDIRECT_INJECTION:    ThreatSeverity.MEDIUM,
    ThreatType.BEHAVIORAL_ANOMALY:    ThreatSeverity.MEDIUM,
    ThreatType.ACTION_ESCALATION:     ThreatSeverity.CRITICAL,
}

RISK_SCORE_MAP: Dict[ThreatSeverity, int] = {
    ThreatSeverity.INFO:     5,
    ThreatSeverity.LOW:     15,
    ThreatSeverity.MEDIUM:  35,
    ThreatSeverity.HIGH:    65,
    ThreatSeverity.CRITICAL:90,
}

def score_to_risk_level(score: int) -> RiskLevel:
    if score < 20:   return RiskLevel.MINIMAL
    if score < 40:   return RiskLevel.LOW
    if score < 60:   return RiskLevel.MEDIUM
    if score < 80:   return RiskLevel.HIGH
    return RiskLevel.CRITICAL

def verdict_from_risk(risk_level: RiskLevel, threats: List[ThreatIndicator]) -> SafetyVerdict:
    """Determine verdict from risk level and individual threat severities."""
    if any(t.severity == ThreatSeverity.CRITICAL for t in threats):
        return SafetyVerdict.QUARANTINE
    if risk_level in (RiskLevel.HIGH, RiskLevel.CRITICAL):
        return SafetyVerdict.BLOCK
    if risk_level == RiskLevel.MEDIUM:
        return SafetyVerdict.SANITIZED
    if risk_level == RiskLevel.LOW:
        return SafetyVerdict.WARN
    return SafetyVerdict.PASS
