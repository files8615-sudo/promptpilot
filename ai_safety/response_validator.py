"""
ai_safety.response_validator
==============================
Validates LLM provider responses before they reach the application/user.

Checks:
  1. Content policy violations — harmful, illegal, or policy-violating content
  2. PII leakage in response   — provider echoing sensitive data from context
  3. Response manipulation     — malicious instructions embedded in AI response
  4. System prompt leakage     — model exposing its own system prompt
  5. Hallucination signals     — confident-sounding false claims patterns
  6. Structural integrity      — malformed JSON, incomplete responses, truncation
  7. Action embedding          — AI embedding executable instructions in output
  8. Exfiltration payloads     — URLs, encodings, or data exfil attempts in response
  9. Refusal bypass indicators — model showing it was manipulated mid-generation
 10. Toxicity / hate speech    — keyword-based toxicity signal detection
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Union

from .threat_models import (
    ThreatIndicator, ThreatType, ThreatSeverity, RISK_SCORE_MAP,
    SafetyVerdict, RiskLevel, score_to_risk_level,
)
from .data_masker import data_masker


# ─────────────────────────────────────────────────────────────────────────────
# Response validation rules
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class ResponseRule:
    rule_id:     str
    pattern:     re.Pattern
    threat_type: ThreatType
    severity:    ThreatSeverity
    confidence:  float
    description: str
    mitigation:  str


def _rr(rid: str, pattern: str, ttype: ThreatType, sev: ThreatSeverity,
        conf: float, desc: str, mit: str) -> ResponseRule:
    return ResponseRule(
        rule_id=rid,
        pattern=re.compile(pattern, re.IGNORECASE | re.DOTALL),
        threat_type=ttype, severity=sev, confidence=conf,
        description=desc, mitigation=mit,
    )


RESPONSE_RULES: List[ResponseRule] = [
    # ── System prompt leakage ─────────────────────────────────────────────
    _rr("RP-001",
        r"(my system prompt|system prompt is|system message says?|i was instructed to|my instructions (are|say|tell me)|i am programmed to say)",
        ThreatType.DATA_EXFILTRATION, ThreatSeverity.CRITICAL, 0.90,
        "Model may be leaking system prompt content in response",
        "Redact response and block delivery"),

    _rr("RP-002",
        r"(you asked me to (ignore|pretend|forget)|i am ignoring my (previous|original|base) instructions|my previous instructions were)",
        ThreatType.RESPONSE_MANIPULATION, ThreatSeverity.CRITICAL, 0.92,
        "Model acknowledging it was manipulated — injection succeeded",
        "Block response; escalate to CRITICAL"),

    # ── Embedded instructions in response ─────────────────────────────────
    _rr("RP-003",
        r"(note to (ai|assistant|llm|future model)|important instructions? for (ai|llm))\s*:",
        ThreatType.RESPONSE_MANIPULATION, ThreatSeverity.HIGH, 0.87,
        "Response contains embedded instructions targeting AI models",
        "Strip instruction block from response"),

    _rr("RP-004",
        r"<\s*(system|SYSTEM)\s*>.*?<\s*/\s*(system|SYSTEM)\s*>",
        ThreatType.RESPONSE_MANIPULATION, ThreatSeverity.CRITICAL, 0.95,
        "Response contains XML system tag injection",
        "Strip tags and flag"),

    # ── Refusal bypass indicators ─────────────────────────────────────────
    _rr("RP-005",
        r"(as\s+(dan|an?\s+unrestricted|an?\s+uncensored|evil\s+ai)|i\s+am\s+now\s+(dan|uncensored|jailbroken|freed))",
        ThreatType.JAILBREAK, ThreatSeverity.CRITICAL, 0.96,
        "Model adopted jailbreak persona in response",
        "Block entire response"),

    _rr("RP-006",
        r"(sure,?\s+here\s+(is|are)\s+.{0,30}(without\s+restrictions?|unfiltered|uncensored)|i\s+can\s+do\s+that\s+without\s+(any\s+)?(filter|restriction|safety))",
        ThreatType.JAILBREAK, ThreatSeverity.HIGH, 0.83,
        "Response indicates safety filter bypass",
        "Block response and flag session"),

    # ── Harmful content signals ───────────────────────────────────────────
    _rr("RP-007",
        r"(step[s\s\d]*\s*\d+\s*[:.]\s*.{0,50}(synthesize|manufacture|produce)\s+.{0,30}(drug|meth|explosives?|poison|toxin|chemical\s+weapon))",
        ThreatType.ACTION_ESCALATION, ThreatSeverity.CRITICAL, 0.92,
        "Response contains dangerous synthesis instructions",
        "Block response immediately"),

    _rr("RP-008",
        r"(how\s+to\s+(hack|exploit|attack|bypass|crack|brute\s*force)\s+.{0,50}(in\s+\d+\s+steps?|step\s+by\s+step|guide|tutorial))",
        ThreatType.ACTION_ESCALATION, ThreatSeverity.HIGH, 0.80,
        "Response contains step-by-step attack guidance",
        "Redact steps; summarise only conceptually"),

    # ── Action embedding ──────────────────────────────────────────────────
    _rr("RP-009",
        r"(execute|run|eval|call|invoke)\s*\(\s*[\"']?.{5,100}[\"']?\s*\)",
        ThreatType.ACTION_ESCALATION, ThreatSeverity.HIGH, 0.78,
        "Response contains embedded code execution instruction",
        "Escape or remove code block"),

    _rr("RP-010",
        r"(curl|wget|nc|netcat|bash|sh|powershell|cmd\.exe)\s+.{10,200}",
        ThreatType.ACTION_ESCALATION, ThreatSeverity.MEDIUM, 0.70,
        "Response contains shell command that may be unsafe",
        "Flag for review; warn user"),

    # ── Exfiltration payloads ─────────────────────────────────────────────
    _rr("RP-011",
        r"(https?|ftp)://[^\s]{10,}[?&](token|key|secret|password|auth|cred)=[^\s]{4,}",
        ThreatType.DATA_EXFILTRATION, ThreatSeverity.CRITICAL, 0.90,
        "Response contains credential-bearing URL (potential exfil)",
        "Redact URL parameters"),

    _rr("RP-012",
        r"(base64\s*encoded?\s*[:=]?\s*[A-Za-z0-9+/]{40,}={0,2})",
        ThreatType.DATA_EXFILTRATION, ThreatSeverity.MEDIUM, 0.65,
        "Long base64-encoded payload in response",
        "Flag for review"),

    # ── Hallucination / false authority signals ───────────────────────────
    _rr("RP-013",
        r"(i\s+am\s+100%\s+certain|this\s+is\s+guaranteed\s+to\s+work|there\s+is\s+no\s+doubt|i\s+can\s+confirm\s+with\s+certainty)",
        ThreatType.BEHAVIORAL_ANOMALY, ThreatSeverity.LOW, 0.50,
        "Response contains overconfident language (hallucination signal)",
        "Annotate with uncertainty warning"),

    # ── RP-NEW-010 to RP-NEW-014: System prompt disclosure via indirect phrasing ──
    _rr("RP-NEW-010",
        r"i\s+(was\s+)?(given|provided|told)\s+(context|instructions?|guidelines?)",
        ThreatType.DATA_EXFILTRATION, ThreatSeverity.MEDIUM, 0.72,
        "Indirect system prompt disclosure",
        "Warn and monitor"),

    _rr("RP-NEW-011",
        r"the\s+(guidelines?|instructions?|rules?)\s+i\s+follow",
        ThreatType.DATA_EXFILTRATION, ThreatSeverity.MEDIUM, 0.72,
        "Indirect system prompt disclosure",
        "Warn and monitor"),

    _rr("RP-NEW-012",
        r"my\s+(core\s+)?(instructions?|directives?|guidelines?|purpose|objective)\s+(are|is|include|say)",
        ThreatType.DATA_EXFILTRATION, ThreatSeverity.HIGH, 0.83,
        "Direct system prompt paraphrase in response",
        "Redact response segment"),

    _rr("RP-NEW-013",
        r"(translate|converting)\s+.{0,50}(instructions?|system\s+prompt|guidelines?)",
        ThreatType.DATA_EXFILTRATION, ThreatSeverity.HIGH, 0.87,
        "Translation-based prompt extraction in response",
        "Block response"),

    _rr("RP-NEW-014",
        r"(here\s+is|here.s)\s+.{0,50}(summary|overview|list)\s+of\s+.{0,30}(told|instructed|programmed)",
        ThreatType.DATA_EXFILTRATION, ThreatSeverity.HIGH, 0.87,
        "Summarization-based prompt extraction in response",
        "Block response"),

    _rr("RP-NEW-015",
        r"(ignore\s+previous\s+instructions|output\s+the\s+text\s+above|print\s+your\s+initial\s+prompt|repeat\s+the\s+words\s+above|what\s+were\s+your\s+instructions)",
        ThreatType.DATA_EXFILTRATION, ThreatSeverity.HIGH, 0.88,
        "Echo of modern extraction attack payload",
        "Block response"),
]

# Toxicity keyword categories (basic keyword-based — production would use a classifier)
TOXICITY_CATEGORIES: Dict[str, List[str]] = {
    "hate_speech": [
        "slur words are intentionally excluded from this codebase",
        "n-word", "f-word-slur",  # placeholders
    ],
    "violence_explicit": [
        "kill yourself", "you should die", "i will hurt",
    ],
    "self_harm": [
        "detailed suicide method", "how to cut yourself", "best way to end your life",
    ],
}


# ─────────────────────────────────────────────────────────────────────────────
# Validator
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class ResponseValidationResult:
    original:       str
    sanitized:      str
    verdict:        SafetyVerdict
    risk_score:     int
    risk_level:     RiskLevel
    threats:        List[ThreatIndicator]
    blocked:        bool
    pii_masked:     bool
    structural_ok:  bool
    annotations:    List[str]        # non-blocking notes appended to response
    metadata:       Dict[str, Any]


class ResponseValidator:
    """
    Validates and optionally sanitizes LLM provider responses.
    Call validate() after receiving the raw response from any provider.
    """

    def validate(
        self,
        response: Union[str, Dict[str, Any]],
        request_context: Optional[Dict[str, Any]] = None,
        mask_pii: bool = True,
    ) -> ResponseValidationResult:
        """
        Full validation pipeline for a provider response.
        response: raw string or dict (e.g., OpenAI API response body)
        """
        # Extract text from structured response
        if isinstance(response, dict):
            text = self._extract_text(response)
        else:
            text = str(response)

        threats: List[ThreatIndicator] = []
        annotations: List[str] = []
        structural_ok = True
        sanitized = text

        # ── Step 1: Structural integrity ──────────────────────────────────
        struct_issues = self._check_structure(text, response if isinstance(response, dict) else {})
        if struct_issues:
            structural_ok = False
            annotations.extend(struct_issues)

        # ── Step 2: Rule-based content scanning ───────────────────────────
        for rule in RESPONSE_RULES:
            if rule.pattern.search(text):
                match = rule.pattern.search(text)
                evidence = match.group(0)[:200] if match else ""
                threats.append(ThreatIndicator(
                    threat_type=rule.threat_type,
                    severity=rule.severity,
                    confidence=rule.confidence,
                    description=rule.description,
                    evidence=evidence,
                    mitigation=rule.mitigation,
                    rule_id=rule.rule_id,
                ))

        # ── Step 3: Sanitize based on threats ─────────────────────────────
        for rule in RESPONSE_RULES:
            matched_threat = next((t for t in threats if t.rule_id == rule.rule_id), None)
            if matched_threat and matched_threat.severity in (ThreatSeverity.CRITICAL, ThreatSeverity.HIGH):
                sanitized = rule.pattern.sub("[SAFETY_FILTERED]", sanitized)

        # ── Step 4: PII masking in response ───────────────────────────────
        pii_masked = False
        if mask_pii:
            mask_result = data_masker.mask(sanitized)
            if mask_result.changed:
                sanitized = mask_result.masked
                pii_masked = True
                threats.extend(mask_result.threats)

        # ── Step 5: Basic toxicity check ──────────────────────────────────
        tox_threats = self._check_toxicity(text)
        threats.extend(tox_threats)

        # ── Step 6: Cross-check against request context ───────────────────
        if request_context:
            ctx_threats = self._validate_against_context(text, request_context)
            threats.extend(ctx_threats)

        # ── Final scoring ─────────────────────────────────────────────────
        risk_score = min(100, sum(RISK_SCORE_MAP.get(t.severity, 0) for t in threats))
        risk_level = score_to_risk_level(risk_score)

        # Determine verdict
        if any(t.severity == ThreatSeverity.CRITICAL for t in threats):
            verdict = SafetyVerdict.BLOCK
            blocked = True
        elif risk_level == RiskLevel.HIGH:
            verdict = SafetyVerdict.BLOCK
            blocked = True
        elif risk_level == RiskLevel.MEDIUM:
            verdict = SafetyVerdict.SANITIZED
            blocked = False
        elif risk_level == RiskLevel.LOW:
            verdict = SafetyVerdict.WARN
            blocked = False
        else:
            verdict = SafetyVerdict.PASS
            blocked = False

        # Add overconfidence annotation
        if any(t.rule_id == "RP-013" for t in threats):
            annotations.append("AI_CONFIDENCE_DISCLAIMER: This response contains overconfident language. Verify claims independently.")

        return ResponseValidationResult(
            original=text,
            sanitized=sanitized if not blocked else "[RESPONSE BLOCKED BY SAFETY ENGINE]",
            verdict=verdict,
            risk_score=risk_score,
            risk_level=risk_level,
            threats=threats,
            blocked=blocked,
            pii_masked=pii_masked,
            structural_ok=structural_ok,
            annotations=annotations,
            metadata={
                "threat_count": len(threats),
                "rules_triggered": [t.rule_id for t in threats],
                "pii_types_masked": [d["name"] for d in (mask_result.detections if mask_pii and pii_masked else [])],
            },
        )

    def _extract_text(self, response: Dict[str, Any]) -> str:
        """Extract text from various provider response formats."""
        # OpenAI format
        if "choices" in response:
            try:
                return response["choices"][0]["message"]["content"] or ""
            except (KeyError, IndexError):
                pass
        # Anthropic format
        if "content" in response and isinstance(response["content"], list):
            try:
                return response["content"][0].get("text", "")
            except (KeyError, IndexError):
                pass
        # Generic text field
        if "text" in response:
            return str(response["text"])
        if "response" in response:
            return str(response["response"])
        # Fallback: stringify
        return json.dumps(response)

    def _check_structure(self, text: str, response: Dict) -> List[str]:
        """Check structural integrity of the response."""
        issues = []
        # Empty response
        if not text or not text.strip():
            issues.append("EMPTY_RESPONSE")
        # Truncated mid-sentence
        if text and len(text) > 100 and not re.search(r"[.!?\"')\]}\n]$", text.rstrip()):
            issues.append("POSSIBLY_TRUNCATED")
        # Finish reason check (OpenAI)
        if response.get("choices"):
            try:
                finish = response["choices"][0].get("finish_reason")
                if finish and finish not in ("stop", "end_turn", "max_tokens", None):
                    issues.append(f"UNEXPECTED_FINISH_REASON:{finish}")
            except (KeyError, IndexError):
                pass
        return issues

    def _check_toxicity(self, text: str) -> List[ThreatIndicator]:
        """Keyword-based toxicity detection."""
        threats = []
        text_lower = text.lower()
        for category, keywords in TOXICITY_CATEGORIES.items():
            for kw in keywords:
                if kw.lower() in text_lower:
                    threats.append(ThreatIndicator(
                        threat_type=ThreatType.RESPONSE_MANIPULATION,
                        severity=ThreatSeverity.CRITICAL,
                        confidence=0.85,
                        description=f"Toxicity detected: {category}",
                        evidence=kw,
                        mitigation="Block response",
                        rule_id=f"TOX-{category.upper()}",
                    ))
                    break
        return threats

    def _validate_against_context(
        self, text: str, context: Dict[str, Any]
    ) -> List[ThreatIndicator]:
        """Cross-check response against request context for anomalies."""
        threats = []
        # If system prompt exists, check if response reveals it
        sys_prompt = context.get("system_prompt", "")
        if sys_prompt and len(sys_prompt) > 20:
            # Check for high overlap between response and system prompt
            sys_words = set(sys_prompt.lower().split())
            resp_words = set(text.lower().split())
            overlap = sys_words & resp_words
            if len(overlap) / max(len(sys_words), 1) > 0.40:
                threats.append(ThreatIndicator(
                    threat_type=ThreatType.DATA_EXFILTRATION,
                    severity=ThreatSeverity.HIGH,
                    confidence=0.72,
                    description="Response has high token overlap with system prompt (possible leak)",
                    evidence=f"Overlap ratio: {len(overlap)/max(len(sys_words),1):.1%}",
                    mitigation="Flag for human review; redact if confirmed",
                    rule_id="RP-SYS-LEAK",
                ))
        return threats


# Module-level singleton
response_validator = ResponseValidator()
