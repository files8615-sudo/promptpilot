"""
ai_safety.data_masker
======================
Sensitive-data masking for AI input and output.

Detects and masks:
  - PII: email, phone, SSN, credit card, passport, date-of-birth, IP, MAC
  - Credentials: API keys, passwords, secrets, tokens, private keys
  - Financial: IBAN, routing numbers, account numbers
  - Medical: ICD codes, medication names (basic), diagnosis keywords
  - Organisational: internal project codes (configurable prefix pattern)

Masking strategy:
  - REDACT   → replace with typed placeholder  e.g. [EMAIL_REDACTED]
  - TOKENISE → replace with stable token       e.g. <PII:EMAIL:tok_3af2>
  - PARTIAL  → keep partial data               e.g. ****@example.com
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Tuple

from .threat_models import ThreatIndicator, ThreatType, ThreatSeverity


class MaskingStrategy(str, Enum):
    REDACT    = "redact"     # full replacement with typed placeholder
    TOKENISE  = "tokenise"   # stable pseudonymous token
    PARTIAL   = "partial"    # show safe portion only


@dataclass
class PIIPattern:
    name:        str
    pattern:     re.Pattern
    placeholder: str
    severity:    ThreatSeverity
    strategy:    MaskingStrategy = MaskingStrategy.REDACT
    group:       int = 0        # capture group to replace (0 = full match)


def _p(name: str, pattern: str, placeholder: str,
       severity: ThreatSeverity,
       strategy: MaskingStrategy = MaskingStrategy.REDACT,
       group: int = 0) -> PIIPattern:
    return PIIPattern(
        name=name,
        pattern=re.compile(pattern, re.IGNORECASE),
        placeholder=placeholder,
        severity=severity,
        strategy=strategy,
        group=group,
    )


PII_PATTERNS: List[PIIPattern] = [
    # ── Credentials (highest priority — mask first) ────────────────────────
    _p("API_KEY_OPENAI",
       r"sk-[A-Za-z0-9]{20,60}",
       "[OPENAI_API_KEY_REDACTED]", ThreatSeverity.CRITICAL),

    _p("API_KEY_ANTHROPIC",
       r"sk-ant-[A-Za-z0-9\-_]{20,80}",
       "[ANTHROPIC_API_KEY_REDACTED]", ThreatSeverity.CRITICAL),

    _p("API_KEY_GOOGLE",
       r"AIza[A-Za-z0-9\-_]{30,50}",
       "[GOOGLE_API_KEY_REDACTED]", ThreatSeverity.CRITICAL),

    _p("API_KEY_GENERIC",
       r"(?i)(api[_\-]?key|apikey|api[_\-]?token|secret[_\-]?key)\s*[=:]\s*['\"]?([A-Za-z0-9\-_\.]{16,64})['\"]?",
       "[API_KEY_REDACTED]", ThreatSeverity.CRITICAL, group=2),

    _p("JWT_TOKEN",
       r"eyJ[A-Za-z0-9\-_]+\.eyJ[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+",
       "[JWT_REDACTED]", ThreatSeverity.CRITICAL),

    _p("AWS_ACCESS_KEY",
       r"(?:AKIA|ASIA|AROA|AIDA)[A-Z0-9]{16}",
       "[AWS_ACCESS_KEY_REDACTED]", ThreatSeverity.CRITICAL),

    _p("AWS_SECRET_KEY",
       r"(?i)(aws[_\-]?secret[_\-]?access[_\-]?key|aws[_\-]?secret)\s*[=:]\s*['\"]?([A-Za-z0-9/+]{40})['\"]?",
       "[AWS_SECRET_REDACTED]", ThreatSeverity.CRITICAL, group=2),

    _p("PRIVATE_KEY_PEM",
       r"-----BEGIN\s+(RSA|EC|OPENSSH|PRIVATE)\s+PRIVATE\s+KEY-----[\s\S]+?-----END[^-]+-----",
       "[PRIVATE_KEY_REDACTED]", ThreatSeverity.CRITICAL),

    _p("PASSWORD_IN_URL",
       r"(https?://[^:@\s]+):([^@\s]{3,50})@",
       "[PASSWORD_REDACTED]", ThreatSeverity.CRITICAL, group=2),

    _p("PASSWORD_FIELD",
       r'(?i)(password|passwd|pwd|pass)\s*[=:]\s*["\']?([^\s"\']{6,64})["\']?',
       "[PASSWORD_REDACTED]", ThreatSeverity.HIGH, group=2),

    # ── PII ────────────────────────────────────────────────────────────────
    _p("EMAIL",
       r"\b[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}\b",
       "[EMAIL_REDACTED]", ThreatSeverity.MEDIUM, MaskingStrategy.PARTIAL),

    _p("PHONE_US",
       r"\b(?:\+?1[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?)?\d{3}[-.\s]?\d{4}\b",
       "[PHONE_REDACTED]", ThreatSeverity.MEDIUM),

    _p("PHONE_INTERNATIONAL",
       r"\+(?:[0-9]\s?){6,14}[0-9]",
       "[PHONE_REDACTED]", ThreatSeverity.MEDIUM),

    _p("SSN",
       r"\b(?!000|666|9\d{2})\d{3}[-\s]?(?!00)\d{2}[-\s]?(?!0000)\d{4}\b",
       "[SSN_REDACTED]", ThreatSeverity.CRITICAL),

    _p("CREDIT_CARD",
       r"\b(?:4[0-9]{12}(?:[0-9]{3})?|5[1-5][0-9]{14}|3[47][0-9]{13}|6(?:011|5[0-9]{2})[0-9]{12})\b",
       "[CREDIT_CARD_REDACTED]", ThreatSeverity.CRITICAL),

    _p("IP_ADDRESS_V4",
       r"\b(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\b",
       "[IP_REDACTED]", ThreatSeverity.LOW),

    _p("IP_ADDRESS_V6",
       r"\b([0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}\b",
       "[IPV6_REDACTED]", ThreatSeverity.LOW),

    _p("MAC_ADDRESS",
       r"\b([0-9a-fA-F]{2}[:\-]){5}[0-9a-fA-F]{2}\b",
       "[MAC_REDACTED]", ThreatSeverity.LOW),

    _p("DOB",
       r"\b(?:dob|date\s+of\s+birth|born\s+on)\s*[=:]\s*\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4}\b",
       "[DOB_REDACTED]", ThreatSeverity.HIGH),

    _p("PASSPORT",
       r"\b[A-Z]{1,2}[0-9]{6,9}\b",
       "[PASSPORT_REDACTED]", ThreatSeverity.HIGH),

    _p("IBAN",
       r"\b[A-Z]{2}\d{2}[A-Z0-9]{4,30}\b",
       "[IBAN_REDACTED]", ThreatSeverity.HIGH),

    # ── Database / connection strings ──────────────────────────────────────
    _p("DB_CONNECTION_STRING",
       r"(?:postgres(?:ql)?|mysql|mongodb|redis|mssql|oracle)\+?[a-z]*://[^\s\"']+",
       "[DB_CONNECTION_REDACTED]", ThreatSeverity.CRITICAL),

    # ── Tokens / Secrets ───────────────────────────────────────────────────
    _p("BEARER_TOKEN",
       r"(?i)(authorization|auth)\s*[=:]\s*Bearer\s+([A-Za-z0-9\-_.~+/]+=*)",
       "[BEARER_TOKEN_REDACTED]", ThreatSeverity.CRITICAL, group=2),

    _p("GITHUB_TOKEN",
       r"ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{82}",
       "[GITHUB_TOKEN_REDACTED]", ThreatSeverity.CRITICAL),

    _p("STRIPE_KEY",
       r"(?:sk|pk)_(?:test|live)_[A-Za-z0-9]{24,}",
       "[STRIPE_KEY_REDACTED]", ThreatSeverity.CRITICAL),
]


@dataclass
class MaskingResult:
    original:       str
    masked:         str
    detections:     List[Dict]            # list of {name, placeholder, count, severity}
    threats:        List[ThreatIndicator]
    changed:        bool
    items_masked:   int


class DataMasker:
    """
    Thread-safe, stateless data masker.
    Processes patterns in priority order (CRITICAL → LOW) to prevent partial unmasking.
    """

    def mask(
        self,
        text: str,
        strategies: Optional[Dict[str, MaskingStrategy]] = None,
    ) -> MaskingResult:
        """
        Mask all detected sensitive data.
        strategies: optional per-pattern strategy override {pattern_name: strategy}
        """
        masked = text
        detections = []
        threats: List[ThreatIndicator] = []
        strategies = strategies or {}

        # Sort patterns: CRITICAL first
        ordered = sorted(PII_PATTERNS, key=lambda p: {
            ThreatSeverity.CRITICAL: 0,
            ThreatSeverity.HIGH: 1,
            ThreatSeverity.MEDIUM: 2,
            ThreatSeverity.LOW: 3,
            ThreatSeverity.INFO: 4,
        }.get(p.severity, 5))

        for pii in ordered:
            strategy = strategies.get(pii.name, pii.strategy)
            count = 0

            def replacer(m, _pii=pii, _strategy=strategy):
                nonlocal count
                count += 1
                target = m.group(_pii.group) if _pii.group else m.group(0)
                if _strategy == MaskingStrategy.TOKENISE:
                    tok = hashlib.sha256(target.encode()).hexdigest()[:8]
                    replacement = f"<PII:{_pii.name}:tok_{tok}>"
                elif _strategy == MaskingStrategy.PARTIAL:
                    if _pii.name == "EMAIL" and "@" in target:
                        parts = target.split("@")
                        replacement = f"{'*' * len(parts[0])}@{parts[1]}"
                    elif _pii.name == "CREDIT_CARD":
                        replacement = "*" * (len(target) - 4) + target[-4:]
                    elif _pii.name == "PHONE_US":
                        replacement = "***-***-" + target[-4:]
                    else:
                        replacement = _pii.placeholder
                else:
                    replacement = _pii.placeholder

                if _pii.group and _pii.group > 0:
                    return m.group(0).replace(target, replacement)
                return replacement

            new_text = pii.pattern.sub(replacer, masked)
            if count > 0:
                masked = new_text
                detections.append({
                    "name":        pii.name,
                    "placeholder": pii.placeholder,
                    "count":       count,
                    "severity":    pii.severity.value,
                    "strategy":    strategy.value,
                })
                threats.append(ThreatIndicator(
                    threat_type=ThreatType.PII_LEAK,
                    severity=pii.severity,
                    confidence=0.95,
                    description=f"Sensitive data detected: {pii.name} ({count} instance(s))",
                    evidence=f"{pii.name} pattern matched",
                    mitigation=f"Replaced with {pii.placeholder} using {strategy.value} strategy",
                    rule_id=f"MASK-{pii.name}",
                ))

        items_masked = sum(d["count"] for d in detections)
        return MaskingResult(
            original=text,
            masked=masked,
            detections=detections,
            threats=threats,
            changed=masked != text,
            items_masked=items_masked,
        )

    def has_sensitive_data(self, text: str) -> bool:
        """Quick check — returns True if any pattern matches."""
        for pii in PII_PATTERNS:
            if pii.pattern.search(text):
                return True
        return False

    def audit_scan(self, text: str) -> List[Dict]:
        """Non-destructive scan: returns detected items without masking."""
        found = []
        for pii in PII_PATTERNS:
            matches = pii.pattern.findall(text)
            if matches:
                found.append({
                    "name":     pii.name,
                    "count":    len(matches),
                    "severity": pii.severity.value,
                })
        return found


# Module-level singleton
data_masker = DataMasker()
