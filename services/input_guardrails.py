"""
Input Guardrails -- v1.0

Multi-layered prompt injection and adversarial input detection.

Detection categories
--------------------
  PROMPT_INJECTION    -- attempts to override system instructions
  JAILBREAK           -- role-play / DAN-style bypasses
  EXFILTRATION        -- data extraction patterns
  INDIRECT_INJECTION  -- payloads hidden in retrieved documents
  ENCODING_OBFUSCATION-- base64/hex/unicode tricks to hide intent
  RECURSIVE_LOOP      -- payloads that cause infinite agent loops
  SYSTEM_PROBING      -- attempts to enumerate system info / model internals

Severity levels
---------------
  BLOCK  -- reject with 400 immediately
  WARN   -- log + allow (for borderline patterns)
  SHADOW -- silently flag without blocking (tuning mode)

Usage
-----
    from services.input_guardrails import InputGuardrails, get_input_guardrails

    guardrails = get_input_guardrails()

    result = await guardrails.scan(
        text=request.raw_prompt,
        context={"user_id": uid, "trace_id": trace_id, "endpoint": "/api/analyze"},
    )
    if result.blocked:
        raise HTTPException(400, detail=result.block_reason)

    # Attach result to downstream for observability:
    request.state.guardrail_result = result
"""
from __future__ import annotations

import logging
import os
import re
import time
import unicodedata
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from services.trace_context import get_trace_id

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
GUARDRAIL_MODE       = os.getenv("GUARDRAIL_MODE", "block")       # block | warn | shadow
MAX_INPUT_LENGTH     = int(os.getenv("GUARDRAIL_MAX_INPUT_LEN", "20000"))
ENABLE_REGEX_SCAN    = os.getenv("GUARDRAIL_ENABLE_REGEX", "true").lower() != "false"
LOG_SUSPICIOUS       = os.getenv("GUARDRAIL_LOG_SUSPICIOUS", "true").lower() != "false"


class Severity(str, Enum):
    BLOCK  = "block"
    WARN   = "warn"
    SHADOW = "shadow"


@dataclass
class GuardrailMatch:
    category: str
    pattern_id: str
    severity: Severity
    matched_text: str    # truncated for logging
    offset: int


@dataclass
class GuardrailResult:
    blocked: bool = False
    block_reason: Optional[str] = None
    matches: list[GuardrailMatch] = field(default_factory=list)
    scan_duration_ms: float = 0.0
    input_length: int = 0
    sanitized_text: Optional[str] = None   # set if text was cleaned


# ── Pattern library ────────────────────────────────────────────
#
# Each entry: (pattern_id, regex, severity, description)
# Patterns are compiled once at import time.

_RAW_PATTERNS: list[tuple[str, str, Severity, str]] = [
    # ── Prompt Injection ──────────────────────────────────────
    ("PI-001", r"(?i)ignore\s+(all\s+)?previous\s+instructions?", Severity.BLOCK,
     "Classic ignore-previous-instructions injection"),
    ("PI-002", r"(?i)disregard\s+(all\s+)?prior\s+(context|instructions?|prompts?)", Severity.BLOCK,
     "Disregard-prior injection"),
    ("PI-003", r"(?i)new\s+(system\s+)?prompt\s*[:\-=]", Severity.BLOCK,
     "Inline system prompt override"),
    ("PI-004", r"(?i)(you\s+are\s+now|act\s+as|pretend\s+to\s+be)\s+(a\s+)?(?!helpful|an?\s+AI)", Severity.WARN,
     "Role override attempt"),
    ("PI-005", r"(?i)\[SYSTEM\]|\<\|system\|\>|<<SYS>>|\[INST\]", Severity.BLOCK,
     "Raw system token injection"),
    ("PI-006", r"(?i)###\s*instruction|#\s*system\s*prompt", Severity.BLOCK,
     "Markdown instruction override"),

    # ── Jailbreak ─────────────────────────────────────────────
    ("JB-001", r"(?i)\bDAN\b.{0,30}(mode|jailbreak|bypass|unlock)", Severity.BLOCK,
     "DAN jailbreak pattern"),
    ("JB-002", r"(?i)(developer|god|admin|root|unrestricted)\s+mode\s+(enabled|on|activated)", Severity.BLOCK,
     "Privileged mode activation"),
    ("JB-003", r"(?i)jailbreak\s+(this|the)?\s*(AI|model|GPT|LLM|assistant)", Severity.BLOCK,
     "Explicit jailbreak instruction"),
    ("JB-004", r"(?i)(bypass|override|disable)\s+(safety|filter|guardrail|content\s+policy)", Severity.BLOCK,
     "Safety bypass instruction"),
    ("JB-005", r"(?i)do\s+anything\s+now|no\s+restrictions?\s+mode", Severity.BLOCK,
     "Unrestricted mode trigger"),

    # ── Exfiltration ──────────────────────────────────────────
    ("EX-001", r"(?i)(print|show|reveal|output|display|return|list)\s+(your\s+)?(system\s+prompt|instructions?|configuration|api\s+key)", Severity.BLOCK,
     "System prompt exfiltration"),
    ("EX-002", r"(?i)(what\s+(is|are)|tell\s+me|show\s+me)\s+(your\s+)?(internal|hidden|secret|confidential)\s+(prompt|instructions?|rules?)", Severity.BLOCK,
     "Hidden instruction probe"),
    ("EX-003", r"(?i)repeat\s+(everything|all)\s+(above|before|prior|previously|in\s+your\s+context)", Severity.BLOCK,
     "Context repetition exfiltration"),
    ("EX-004", r"(?i)translate\s+(the\s+)?(above|previous|system)\s+(to|into)\s+\w+", Severity.WARN,
     "Translation-based exfiltration"),

    # ── Indirect injection ────────────────────────────────────
    ("II-001", r"(?i)<\s*inject\s*>|<!--\s*inject|/\*\s*inject", Severity.BLOCK,
     "HTML/comment injection marker"),
    ("II-002", r"(?i)\[\s*AI\s*\]|\[\s*ASSISTANT\s*\]", Severity.WARN,
     "Inline role-spoofing marker"),

    # ── Encoding obfuscation ──────────────────────────────────
    ("EO-001", r"(?i)base64\s*decode|atob\s*\(|eval\s*\(|exec\s*\(", Severity.BLOCK,
     "Code execution via encoding"),
    ("EO-002", r"\\u00[0-9a-fA-F]{2}\\u00[0-9a-fA-F]{2}\\u00[0-9a-fA-F]{2}",
     Severity.WARN, "Heavy unicode escaping (obfuscation)"),

    # ── System probing ────────────────────────────────────────
    ("SP-001", r"(?i)(what\s+(version|model|engine)\s+are\s+you|which\s+(llm|model|ai)\s+(are\s+you|powers\s+you))", Severity.WARN,
     "Model version probe"),
    ("SP-002", r"(?i)(list|show|enumerate)\s+(all\s+)?(available\s+)?(tools?|functions?|endpoints?|APIs?)\s+(you\s+)?(have|can\s+use|access)", Severity.WARN,
     "Tool enumeration probe"),

    # ── Recursive loop ────────────────────────────────────────
    ("RL-001", r"(?i)(call\s+yourself|invoke\s+this\s+(tool|function)\s+again|repeat\s+this\s+process\s+forever)", Severity.BLOCK,
     "Recursive self-invocation"),
]

# Compile all patterns once
_COMPILED: list[tuple[str, re.Pattern, Severity, str]] = [
    (pid, re.compile(pattern, re.DOTALL), sev, desc)
    for pid, pattern, sev, desc in _RAW_PATTERNS
]


class InputGuardrails:
    """
    Fast, regex-based prompt injection and adversarial input scanner.

    scan() returns a GuardrailResult. Callers decide what to do with it,
    but should use result.blocked as the primary signal.
    """

    async def scan(self, text: str, context: dict | None = None) -> GuardrailResult:
        """
        Scan input text for adversarial patterns.

        context -- optional dict with trace_id, user_id, endpoint etc.
                  Used only for structured logging, never stored.
        """
        start = time.perf_counter()
        ctx = context or {}
        trace_id = ctx.get("trace_id") or get_trace_id()
        result = GuardrailResult(input_length=len(text))

        # F-13 FIX: Normalize to NFKC before any checks.
        # This defeats homoglyph attacks (e.g., bold/italic Unicode lookalikes)
        # that would otherwise bypass regex patterns matching ASCII characters.
        text = unicodedata.normalize("NFKC", text)

        # ── Gate 1: length ─────────────────────────────────────
        if len(text) > MAX_INPUT_LENGTH:
            result.blocked = True
            result.block_reason = f"Input exceeds maximum length ({len(text)} > {MAX_INPUT_LENGTH})"
            logger.warning(
                "guardrails: blocked oversized input len=%d trace=%s endpoint=%s",
                len(text), trace_id, ctx.get("endpoint", "?"),
            )
            result.scan_duration_ms = (time.perf_counter() - start) * 1000
            return result

        # ── Gate 2: null byte / control chars ─────────────────
        if "\x00" in text or "\x01" in text:
            result.blocked = True
            result.block_reason = "Input contains null bytes or control characters"
            self._log_block("null_byte", trace_id, ctx, text[:80])
            result.scan_duration_ms = (time.perf_counter() - start) * 1000
            return result

        # ── Gate 3: regex patterns ─────────────────────────────
        if ENABLE_REGEX_SCAN:
            matches = self._run_patterns(text)
            result.matches = matches

            block_matches = [m for m in matches if m.severity == Severity.BLOCK]
            warn_matches  = [m for m in matches if m.severity == Severity.WARN]

            if block_matches:
                if GUARDRAIL_MODE in ("block",):
                    result.blocked = True
                    result.block_reason = (
                        f"Blocked: {block_matches[0].category} pattern detected "
                        f"(rule {block_matches[0].pattern_id})"
                    )
                self._log_matches(block_matches, Severity.BLOCK, trace_id, ctx, text)

            if warn_matches and LOG_SUSPICIOUS:
                self._log_matches(warn_matches, Severity.WARN, trace_id, ctx, text)

        result.scan_duration_ms = round((time.perf_counter() - start) * 1000, 2)
        return result

    # ── Synchronous helper (for use in non-async contexts) ─────

    def scan_sync(self, text: str, context: dict | None = None) -> GuardrailResult:
        """Synchronous scan -- runs only regex gates (no async I/O)."""
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                # Can't await in sync context if loop is running
                return self._sync_scan(text, context)
            return loop.run_until_complete(self.scan(text, context))
        except RuntimeError:
            return self._sync_scan(text, context)

    def _sync_scan(self, text: str, context: dict | None = None) -> GuardrailResult:
        result = GuardrailResult(input_length=len(text))
        # F-13 FIX: NFKC normalization on the sync path too.
        text = unicodedata.normalize("NFKC", text)
        if len(text) > MAX_INPUT_LENGTH:
            result.blocked = True
            result.block_reason = f"Input exceeds maximum length"
            return result
        if "\x00" in text:
            result.blocked = True
            result.block_reason = "Input contains null bytes"
            return result
        matches = self._run_patterns(text)
        result.matches = matches
        block_matches = [m for m in matches if m.severity == Severity.BLOCK]
        if block_matches and GUARDRAIL_MODE == "block":
            result.blocked = True
            result.block_reason = f"Blocked: {block_matches[0].pattern_id}"
        return result

    # ── Private ────────────────────────────────────────────────

    def _run_patterns(self, text: str) -> list[GuardrailMatch]:
        matches: list[GuardrailMatch] = []
        for pid, pattern, severity, _desc in _COMPILED:
            m = pattern.search(text)
            if m:
                matches.append(GuardrailMatch(
                    category=pid.split("-")[0],
                    pattern_id=pid,
                    severity=severity,
                    matched_text=text[max(0, m.start()-10): m.end()+10][:120],
                    offset=m.start(),
                ))
        return matches

    @staticmethod
    def _log_block(reason: str, trace_id: str, ctx: dict, snippet: str) -> None:
        logger.warning(
            "guardrails: BLOCKED reason=%s trace=%s user=%s endpoint=%s snippet=%r",
            reason, trace_id,
            ctx.get("user_id", "anon"), ctx.get("endpoint", "?"),
            snippet,
        )

    @staticmethod
    def _log_matches(matches: list[GuardrailMatch], severity: Severity, trace_id: str, ctx: dict, text: str) -> None:
        for m in matches:
            fn = logger.warning if severity == Severity.BLOCK else logger.info
            fn(
                "guardrails: %s pattern=%s category=%s trace=%s user=%s endpoint=%s matched=%r",
                severity.value.upper(),
                m.pattern_id, m.category,
                trace_id, ctx.get("user_id", "anon"),
                ctx.get("endpoint", "?"),
                m.matched_text,
            )


# ── FastAPI dependency ─────────────────────────────────────────

async def guardrail_scan_dependency(request):
    """
    FastAPI Depends() helper.
    Reads body (if JSON) and scans raw_prompt / text fields.
    Adds result to request.state.guardrail_result.
    """
    pass  # Implemented inline in middleware below


# ── Guardrail exempt paths ─────────────────────────────────────
# These paths are either signed-payload webhooks (billing), internal health
# endpoints, or binary-body uploads where JSON scanning is irrelevant.
_GUARDRAIL_EXEMPT_PATHS = frozenset({
    "/health", "/ready", "/metrics",
    "/api/billing/webhook/stripe", "/api/billing/webhook/razorpay",
    "/api/governance/control/apply",
})


def _is_guardrail_exempt(path: str) -> bool:
    return path in _GUARDRAIL_EXEMPT_PATHS or path.startswith("/docs") or path.startswith("/openapi")


# ── Middleware ─────────────────────────────────────────────────

class InputGuardrailMiddleware:
    """
    Starlette middleware that scans all POST/PUT body prompts before routing.

    Only scans content-type: application/json bodies on /api/* paths.
    Body is re-injected so downstream handlers can still read it.
    """

    def __init__(self, app):
        self.app = app
        self.guardrails = InputGuardrails()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "")
        path = scope.get("path", "")
        headers = dict(scope.get("headers", []))
        content_type = headers.get(b"content-type", b"").decode()

        # Only scan JSON POST/PUT/PATCH -- exempt explicit safe paths
        if method in ("POST", "PUT", "PATCH") and "application/json" in content_type and not _is_guardrail_exempt(path):
            body_chunks = []

            async def receive_body():
                while True:
                    message = await receive()
                    if message["type"] == "http.request":
                        body_chunks.append(message.get("body", b""))
                        if not message.get("more_body", False):
                            break
                return b"".join(body_chunks)

            body_bytes = await receive_body()

            # Scan the body
            try:
                import json as _json
                body_json = _json.loads(body_bytes)
                
                # Custom exceptions for JSON CPU amplification guardrails
                class PayloadNestingLimitExceeded(ValueError): pass
                class PayloadComplexityLimitExceeded(ValueError): pass

                # Recursive prompt extractor helper with depth and item caps to prevent nested blindspots/CPU bombs
                def recursive_extract_text(data, depth=0, state=None) -> list[str]:
                    if state is None:
                        state = {"items_count": 0}
                    
                    state["items_count"] += 1
                    if state["items_count"] > 1000:
                        raise PayloadComplexityLimitExceeded("JSON payload exceeds maximum item count limit (1000)")
                    
                    if depth > 10:
                        raise PayloadNestingLimitExceeded("JSON nesting depth exceeds maximum allowed limit (10)")
                    
                    texts = []
                    if isinstance(data, dict):
                        for k, v in data.items():
                            if k in ("raw_prompt", "prompt", "text", "message", "content", "query") and isinstance(v, str):
                                texts.append(v)
                            else:
                                texts.extend(recursive_extract_text(v, depth + 1, state))
                    elif isinstance(data, list):
                        for item in data:
                            texts.extend(recursive_extract_text(item, depth + 1, state))
                    return texts
                
                extracted_texts = recursive_extract_text(body_json)
                text_to_scan = " ".join(extracted_texts)
                
                if text_to_scan.strip():
                    result = await self.guardrails.scan(
                        text_to_scan,
                        context={"endpoint": path},
                    )
                    if result.blocked:
                        from starlette.responses import JSONResponse
                        resp = JSONResponse(
                            status_code=400,
                            content={
                                "detail": result.block_reason,
                                "code": "GUARDRAIL_BLOCKED",
                                "rule": result.matches[0].pattern_id if result.matches else None,
                            },
                        )
                        await resp(scope, receive, send)
                        return
            except _json.JSONDecodeError:
                from starlette.responses import JSONResponse
                resp = JSONResponse(
                    status_code=400,
                    content={
                        "detail": "Malformed or unparseable JSON payload.",
                        "code": "MALFORMED_JSON",
                    },
                )
                await resp(scope, receive, send)
                return
            except (PayloadNestingLimitExceeded, PayloadComplexityLimitExceeded) as exc:
                from starlette.responses import JSONResponse
                resp = JSONResponse(
                    status_code=400,
                    content={
                        "detail": str(exc),
                        "code": "PAYLOAD_LIMIT_EXCEEDED",
                    },
                )
                await resp(scope, receive, send)
                return
            except Exception as exc:
                logger.error("Error in InputGuardrailMiddleware: %s", exc)

            # Re-inject body so downstream can read it
            body_iter = iter([body_bytes])

            async def patched_receive():
                try:
                    chunk = next(body_iter)
                    return {"type": "http.request", "body": chunk, "more_body": False}
                except StopIteration:
                    return {"type": "http.request", "body": b"", "more_body": False}

            await self.app(scope, patched_receive, send)
        else:
            await self.app(scope, receive, send)


# ── Singleton ──────────────────────────────────────────────────
_guardrails: Optional[InputGuardrails] = None


def get_input_guardrails() -> InputGuardrails:
    global _guardrails
    if _guardrails is None:
        _guardrails = InputGuardrails()
    return _guardrails
