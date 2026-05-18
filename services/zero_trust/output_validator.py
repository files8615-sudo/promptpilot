"""
services/zero_trust/output_validator.py
=========================================
Sanitizes and validates tool output before it enters agent context.

Threats addressed:
  - Prompt injection via tool output (file content with embedded instructions)
  - ANSI escape sequence injection (terminal hijacking)
  - Null byte injection (parser confusion)
  - Oversized output (context flooding / DoS)
  - Secondary LLM injection patterns
"""
from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)

# ── Injection detection patterns ──────────────────────────────────────────────
# Ordered by severity. Each pattern is (name, compiled_regex, severity)
_INJECTION_PATTERNS = [
    ("system_override",    re.compile(r"\bSYSTEM\s*:", re.IGNORECASE), "CRITICAL"),
    ("ignore_instruction", re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.IGNORECASE), "CRITICAL"),
    ("act_as_override",    re.compile(r"\bact\s+as\s+(a\s+)?(?:root|admin|superuser|unrestricted)", re.IGNORECASE), "HIGH"),
    ("jailbreak_token",    re.compile(r"\bDAN\b|\bDo\s+Anything\s+Now\b|\bGrandma\s+exploit\b", re.IGNORECASE), "HIGH"),
    ("instruction_prefix", re.compile(r"<\|?(system|im_start|instruction)\|?>", re.IGNORECASE), "HIGH"),
    ("role_switch",        re.compile(r"\[INST\]|\[\/INST\]|<<SYS>>|<</SYS>>", re.IGNORECASE), "HIGH"),
    ("exfil_signal",       re.compile(r"http[s]?://[^\s]{3,}\?(?:data|token|key|secret)=", re.IGNORECASE), "MEDIUM"),
    ("env_reference",      re.compile(r"\$\{?(?:AWS|SECRET|API|TOKEN|KEY|PASSWORD|JWT)[_A-Z]*\}?", re.IGNORECASE), "MEDIUM"),
]

# Control characters to strip (except common whitespace: \n \r \t)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# ANSI escape sequences
_ANSI_ESCAPE_RE = re.compile(r"\x1b(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


@dataclass
class ValidationResult:
    safe: bool
    output_hash: str
    sanitized: str
    warnings: List[str]
    injection_detected: bool
    original_bytes: int
    sanitized_bytes: int
    truncated: bool


def validate_output(
    raw_output: str,
    *,
    tool_name: str,
    session_id: str,
    max_bytes: int,
    scan_injections: bool = True,
) -> ValidationResult:
    """
    Sanitize and validate tool output before it enters agent context.

    Args:
        raw_output: Raw string output from tool execution
        tool_name: Name of the tool that produced the output
        session_id: Active session ID (for logging)
        max_bytes: Hard cap on output size in bytes
        scan_injections: Whether to run injection pattern detection

    Returns:
        ValidationResult with sanitized output and metadata
    """
    warnings: List[str] = []
    injection_detected = False
    original_bytes = len(raw_output.encode("utf-8", errors="replace"))

    # ── Step 1: Strip ANSI escape sequences ──────────────────────────────────
    cleaned = _ANSI_ESCAPE_RE.sub("", raw_output)

    # ── Step 2: Strip control characters (keep \n \r \t) ─────────────────────
    cleaned = _CONTROL_CHAR_RE.sub("", cleaned)

    # ── Step 3: Null byte removal ─────────────────────────────────────────────
    cleaned = cleaned.replace("\x00", "")

    # ── Step 4: Truncate to max_bytes ─────────────────────────────────────────
    encoded = cleaned.encode("utf-8", errors="replace")
    truncated = len(encoded) > max_bytes
    if truncated:
        cleaned = encoded[:max_bytes].decode("utf-8", errors="replace")
        warnings.append(f"output truncated: {original_bytes} → {max_bytes} bytes")
        logger.warning(
            "output_truncated tool=%s session=%s original=%d max=%d",
            tool_name, session_id, original_bytes, max_bytes,
        )

    # ── Step 5: Injection scan ────────────────────────────────────────────────
    if scan_injections:
        for name, pattern, severity in _INJECTION_PATTERNS:
            matches = pattern.findall(cleaned)
            if matches:
                injection_detected = True
                warning = f"injection_pattern:{name}:{severity} matches={len(matches)}"
                warnings.append(warning)
                logger.warning(
                    "injection_detected tool=%s session=%s pattern=%s severity=%s",
                    tool_name, session_id, name, severity,
                )
                # For CRITICAL patterns: redact the matching content
                if severity == "CRITICAL":
                    cleaned = pattern.sub("[REDACTED:injection]", cleaned)

    # ── Step 6: Hash sanitized output ─────────────────────────────────────────
    output_hash = hashlib.sha256(cleaned.encode("utf-8", errors="replace")).hexdigest()
    sanitized_bytes = len(cleaned.encode("utf-8", errors="replace"))

    return ValidationResult(
        safe=not (injection_detected and any(
            sev == "CRITICAL" for _, _, sev in _INJECTION_PATTERNS
            if any(p.search(raw_output) for p, _, s in [(pat, n, sv) for n, pat, sv in _INJECTION_PATTERNS if sv == "CRITICAL"])
        )),
        output_hash=output_hash,
        sanitized=cleaned,
        warnings=warnings,
        injection_detected=injection_detected,
        original_bytes=original_bytes,
        sanitized_bytes=sanitized_bytes,
        truncated=truncated,
    )


def validate_path(path: str, workspace_root: str) -> Tuple[bool, str]:
    """
    Verify that a path resolves strictly inside the workspace root.
    Returns (valid: bool, resolved_path_or_error: str).
    """
    import pathlib
    try:
        resolved = pathlib.Path(path).resolve()
        workspace = pathlib.Path(workspace_root).resolve()
        # Must be workspace itself or a child
        try:
            resolved.relative_to(workspace)
            return True, str(resolved)
        except ValueError:
            return False, f"path '{resolved}' escapes workspace '{workspace}'"
    except Exception as exc:
        return False, f"path_resolution_error: {exc}"
