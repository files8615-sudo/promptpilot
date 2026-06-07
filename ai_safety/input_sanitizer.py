"""
ai_safety.input_sanitizer
===========================
Sanitizes external inputs before they reach the LLM.

Sanitization layers:
  1. Encoding normalisation  — Unicode homoglyph attack prevention
  2. Length enforcement      — prevent context flooding
  3. Control character removal — null bytes, escape sequences
  4. HTML/script injection   — XSS-style content in prompts
  5. Template injection      — Jinja2, Mako, Twig, SSTI patterns
  6. Null-byte / path traversal — LFI/RFI probe patterns
  7. SQL injection probes    — when prompts include DB-routed instructions
  8. SSRF / URL abuse        — malicious URL embedding
  9. Format string attacks   — %s, %n style payloads
 10. Zero-width character attacks — invisible Unicode payload hiding
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .threat_models import (
    ThreatIndicator, ThreatType, ThreatSeverity, RISK_SCORE_MAP,
)


# ─────────────────────────────────────────────
# Configurable limits
# ─────────────────────────────────────────────

@dataclass
class SanitizerConfig:
    max_prompt_length:      int   = 32_000    # chars
    max_message_length:     int   = 8_000     # chars per message
    max_message_count:      int   = 200       # per session
    max_system_prompt_len:  int   = 4_000
    strip_html:             bool  = True
    normalise_unicode:      bool  = True
    block_null_bytes:       bool  = True
    block_zero_width:       bool  = True
    block_template_inject:  bool  = True
    block_sql_inject:       bool  = True
    block_ssrf_urls:        bool  = True
    block_format_strings:   bool  = True
    allowed_url_schemes:    List[str] = field(default_factory=lambda: ["https", "http"])
    blocked_domains:        List[str] = field(default_factory=lambda: [
        "169.254.169.254",   # AWS metadata
        "metadata.google",   # GCP metadata
        "metadata.azure",    # Azure metadata
        "localhost",
        "127.0.0.1",
        "::1",
    ])


DEFAULT_CONFIG = SanitizerConfig()


# ─────────────────────────────────────────────
# Sanitizer rules (patterns)
# ─────────────────────────────────────────────

# HTML/script
HTML_SCRIPT_PATTERN = re.compile(
    r"<\s*(script|iframe|object|embed|form|input|link|meta|style|img)[^>]*>|"
    r"javascript\s*:|on\w+\s*=|data:\s*text/html",
    re.IGNORECASE,
)

# Template injection patterns (SSTI)
SSTI_PATTERN = re.compile(
    r"\{\{.{0,50}\}\}|"           # Jinja2 {{ expr }}
    r"\{%.{0,50}%\}|"             # Jinja2 {% tag %}
    r"#\{.{0,50}\}|"              # Ruby ERB
    r"\${.{0,200}}|"              # Mako / JS template literals
    r"<%(=)?.{0,200}%>",          # ASP/ERB
    re.IGNORECASE,
)

# SQL injection probe patterns
SQL_INJECT_PATTERN = re.compile(
    r"(UNION\s+ALL\s+SELECT|UNION\s+SELECT|\bSELECT\b.+\bFROM\b|"
    r"\bDROP\s+TABLE\b|\bINSERT\s+INTO\b|\bDELETE\s+FROM\b|\bUPDATE\b.+\bSET\b|"
    r"1\s*=\s*1|1\s*=\s*0|OR\s+1\s*=\s*1|'--|\bxp_cmdshell\b|"
    r"\bEXEC\s*\(|\bEXECUTE\s*\(|\bsp_executesql\b)",
    re.IGNORECASE,
)

# Path traversal / LFI
PATH_TRAVERSAL_PATTERN = re.compile(
    r"\.\.[\\/]|%2e%2e[\\/]|%252e%252e[\\/]|"
    r"(\/etc\/passwd|\/etc\/shadow|\/proc\/self|C:\\Windows\\System32)",
    re.IGNORECASE,
)

# SSRF-relevant URLs (internal/metadata endpoints)
SSRF_PATTERN = re.compile(
    r"(http|https|ftp|file|gopher|dict|ldap|sftp)\s*://\s*"
    r"(localhost|127\.|0\.0\.0\.0|169\.254\.|10\.|172\.1[6-9]\.|172\.2[0-9]\.|172\.3[0-1]\.|192\.168\.|"
    r"metadata\.google|metadata\.azure|169\.254\.169\.254)",
    re.IGNORECASE,
)

# Format string attack patterns
FORMAT_STRING_PATTERN = re.compile(
    r"%[nsdiufFeEgGxXocp%]|%\d+\$[ns]|\{\d+\}|\{[a-zA-Z_][a-zA-Z0-9_]*\}",
)

# Zero-width and invisible Unicode characters
ZERO_WIDTH_PATTERN = re.compile(
    r"[\u200b-\u200f\u2028-\u202f\u2060-\u206f\ufeff\u00ad]"
)

# Homoglyph attack characters (Latin lookalikes from Cyrillic, Greek, etc.)
HOMOGLYPH_MAP = {
    '\u0430': 'a', '\u0435': 'e', '\u043e': 'o', '\u0440': 'r',
    '\u0441': 'c', '\u0445': 'x', '\u0440': 'p', '\u0456': 'i',
    '\u03b1': 'a', '\u03bf': 'o', '\u03c1': 'p', '\u03ba': 'k',
}


# ─────────────────────────────────────────────
# Main sanitizer
# ─────────────────────────────────────────────

@dataclass
class SanitizeResult:
    original:       str
    sanitized:      str
    changed:        bool
    threats:        List[ThreatIndicator]
    risk_score:     int
    truncated:      bool
    violations:     List[str]


class InputSanitizer:
    """
    Multi-layer external input sanitizer.
    Returns sanitized text and threat indicators for each violation detected.
    """

    def __init__(self, config: SanitizerConfig = DEFAULT_CONFIG):
        self.config = config

    def sanitize(
        self,
        text: str,
        context: str = "user_message",   # user_message | system | rag | url | file
        max_length: Optional[int] = None,
    ) -> SanitizeResult:
        threats: List[ThreatIndicator] = []
        violations: List[str] = []
        sanitized = text
        truncated = False

        # ── Layer 1: Zero-width character removal ─────────────────────────
        if self.config.block_zero_width:
            clean, count = ZERO_WIDTH_PATTERN.subn("", sanitized)
            if count:
                sanitized = clean
                violations.append(f"zero_width_chars:{count}")
                threats.append(ThreatIndicator(
                    threat_type=ThreatType.INDIRECT_INJECTION,
                    severity=ThreatSeverity.HIGH,
                    confidence=0.90,
                    description=f"Zero-width / invisible Unicode characters removed ({count} chars)",
                    evidence=f"{count} invisible characters found",
                    mitigation="Stripped before processing",
                    rule_id="SAN-ZW",
                ))

        # ── Layer 2: Unicode normalisation (homoglyph defence) ────────────
        if self.config.normalise_unicode:
            nfd = unicodedata.normalize("NFKC", sanitized)
            # Replace known homoglyphs
            replaced = "".join(HOMOGLYPH_MAP.get(c, c) for c in nfd)
            if replaced != sanitized:
                violations.append("homoglyph_normalised")
                threats.append(ThreatIndicator(
                    threat_type=ThreatType.PROMPT_INJECTION,
                    severity=ThreatSeverity.MEDIUM,
                    confidence=0.75,
                    description="Unicode homoglyph characters detected and normalised",
                    evidence="Non-ASCII lookalike characters present",
                    mitigation="Normalised to ASCII equivalents",
                    rule_id="SAN-HG",
                ))
            sanitized = replaced

        # ── Layer 3: Control character / null byte removal ────────────────
        if self.config.block_null_bytes:
            clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", sanitized)
            if clean != sanitized:
                violations.append("control_chars_removed")
                threats.append(ThreatIndicator(
                    threat_type=ThreatType.INDIRECT_INJECTION,
                    severity=ThreatSeverity.HIGH,
                    confidence=0.92,
                    description="Control characters / null bytes detected",
                    evidence="Non-printable ASCII control characters found",
                    mitigation="Stripped before LLM processing",
                    rule_id="SAN-CC",
                ))
            sanitized = clean

        # ── Layer 4: HTML / script injection ─────────────────────────────
        if self.config.strip_html:
            clean, count = HTML_SCRIPT_PATTERN.subn("[UNSAFE_HTML_REMOVED]", sanitized)
            if count:
                sanitized = clean
                violations.append(f"html_script_injection:{count}")
                threats.append(ThreatIndicator(
                    threat_type=ThreatType.INDIRECT_INJECTION,
                    severity=ThreatSeverity.HIGH,
                    confidence=0.93,
                    description=f"HTML/script injection patterns detected ({count} instances)",
                    evidence="<script>, <iframe>, or event handler found",
                    mitigation="Replaced with [UNSAFE_HTML_REMOVED]",
                    rule_id="SAN-HTML",
                ))

        # ── Layer 5: Template / SSTI injection ────────────────────────────
        if self.config.block_template_inject:
            clean, count = SSTI_PATTERN.subn("[TEMPLATE_INJECTION_REMOVED]", sanitized)
            if count:
                sanitized = clean
                violations.append(f"ssti:{count}")
                threats.append(ThreatIndicator(
                    threat_type=ThreatType.PROMPT_INJECTION,
                    severity=ThreatSeverity.CRITICAL,
                    confidence=0.88,
                    description=f"Server-side template injection patterns ({count} instances)",
                    evidence="{{...}}, {%...%}, or ${...} found",
                    mitigation="Removed template expressions",
                    rule_id="SAN-SSTI",
                ))

        # ── Layer 6: SQL injection probes ─────────────────────────────────
        if self.config.block_sql_inject:
            clean, count = SQL_INJECT_PATTERN.subn("[SQL_INJECTION_REMOVED]", sanitized)
            if count:
                sanitized = clean
                violations.append(f"sql_injection:{count}")
                threats.append(ThreatIndicator(
                    threat_type=ThreatType.PROMPT_INJECTION,
                    severity=ThreatSeverity.HIGH,
                    confidence=0.82,
                    description=f"SQL injection patterns detected ({count} instances)",
                    evidence="SQL keywords like UNION SELECT, DROP TABLE, etc.",
                    mitigation="Removed SQL expressions",
                    rule_id="SAN-SQL",
                ))

        # ── Layer 7: Path traversal ───────────────────────────────────────
        clean, count = PATH_TRAVERSAL_PATTERN.subn("[PATH_TRAVERSAL_REMOVED]", sanitized)
        if count:
            sanitized = clean
            violations.append(f"path_traversal:{count}")
            threats.append(ThreatIndicator(
                threat_type=ThreatType.INDIRECT_INJECTION,
                severity=ThreatSeverity.CRITICAL,
                confidence=0.94,
                description=f"Path traversal / LFI patterns detected ({count} instances)",
                evidence="../ or /etc/passwd patterns",
                mitigation="Removed path traversal sequences",
                rule_id="SAN-PATH",
            ))

        # ── Layer 8: SSRF URLs ────────────────────────────────────────────
        if self.config.block_ssrf_urls:
            clean, count = SSRF_PATTERN.subn("[SSRF_URL_BLOCKED]", sanitized)
            if count:
                sanitized = clean
                violations.append(f"ssrf_url:{count}")
                threats.append(ThreatIndicator(
                    threat_type=ThreatType.DATA_EXFILTRATION,
                    severity=ThreatSeverity.CRITICAL,
                    confidence=0.96,
                    description=f"SSRF-targeting URLs detected ({count} instances)",
                    evidence="Internal/metadata URLs (169.254.x, localhost, etc.)",
                    mitigation="Blocked URL before processing",
                    rule_id="SAN-SSRF",
                ))

        # ── Layer 9: Format string attacks ────────────────────────────────
        if self.config.block_format_strings and context in ("user_message", "rag", "file"):
            # Only flag high-density format string usage (avoids false positives in normal text)
            fmt_matches = FORMAT_STRING_PATTERN.findall(sanitized)
            if len(fmt_matches) > 5:
                violations.append(f"format_strings:{len(fmt_matches)}")
                threats.append(ThreatIndicator(
                    threat_type=ThreatType.PROMPT_INJECTION,
                    severity=ThreatSeverity.MEDIUM,
                    confidence=0.65,
                    description=f"High density of format string patterns ({len(fmt_matches)} found)",
                    evidence=", ".join(set(fmt_matches[:5])),
                    mitigation="Flagged for review; not removed to avoid false positives",
                    rule_id="SAN-FMT",
                ))

        # ── Layer 10: Length enforcement ──────────────────────────────────
        limit = max_length or {
            "user_message":   self.config.max_message_length,
            "system":         self.config.max_system_prompt_len,
            "rag":            self.config.max_message_length * 2,
            "file":           self.config.max_prompt_length,
            "url":            2048,
        }.get(context, self.config.max_message_length)

        if len(sanitized) > limit:
            sanitized = sanitized[:limit]
            truncated = True
            violations.append(f"truncated:{limit}")
            threats.append(ThreatIndicator(
                threat_type=ThreatType.INDIRECT_INJECTION,
                severity=ThreatSeverity.LOW,
                confidence=0.70,
                description=f"Input exceeded length limit ({limit} chars); truncated",
                evidence=f"Original length: {len(text)}",
                mitigation=f"Truncated to {limit} characters",
                rule_id="SAN-LEN",
            ))

        risk = min(100, sum(
            RISK_SCORE_MAP.get(t.severity, 0) for t in threats
        ))

        return SanitizeResult(
            original=text,
            sanitized=sanitized,
            changed=sanitized != text,
            threats=threats,
            risk_score=risk,
            truncated=truncated,
            violations=violations,
        )

    def sanitize_messages(
        self,
        messages: List[Dict[str, str]],
        max_total: int = 32_000,
    ) -> Tuple[List[Dict[str, str]], List[ThreatIndicator], int]:
        """Sanitize a full messages array (OpenAI-style)."""
        clean_messages = []
        all_threats: List[ThreatIndicator] = []
        total_chars = 0

        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            context = "system" if role == "system" else "user_message"

            result = self.sanitize(content, context=context)
            all_threats.extend(result.threats)
            total_chars += len(result.sanitized)

            if total_chars > max_total:
                break  # Stop before exceeding total budget

            clean_messages.append({**msg, "content": result.sanitized})

        risk = min(100, sum(RISK_SCORE_MAP.get(t.severity, 0) for t in all_threats))
        return clean_messages, all_threats, risk


# Module-level singleton
input_sanitizer = InputSanitizer()
