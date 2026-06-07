"""
services/output_safety.py -- Tiered Failure Safety Filter

Phase 1 (sync regex, <2ms) -> FAIL CLOSED: PII redaction + injection stripping
Phase 2 (async LLM)        -> FAIL OPEN:  unsafe content + LLM classifier w/ circuit breaker
"""
from __future__ import annotations
import asyncio, logging, re, time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


class SafetyBlockedError(RuntimeError):
    """Phase 1 (PII/injection) could not complete -- response MUST be blocked."""


# ── Circuit Breaker (LLM classifier only) ─────────────────────────────────
class _CircuitBreaker:
    FAILURE_THRESHOLD = 5
    RECOVERY_TIMEOUT = 120.0
    WINDOW_SECONDS = 60.0

    def __init__(self):
        self._state = "CLOSED"
        self._failure_times: List[float] = []
        self._opened_at = 0.0
        self._lock = asyncio.Lock()

    async def allow(self) -> bool:
        async with self._lock:
            if self._state == "CLOSED":
                return True
            if self._state == "OPEN":
                if time.monotonic() - self._opened_at >= self.RECOVERY_TIMEOUT:
                    self._state = "HALF-OPEN"
                    logger.info("safety_cb: HALF-OPEN probe allowed")
                    return True
                return False
            return True  # HALF-OPEN: allow probe

    async def record_failure(self):
        async with self._lock:
            now = time.monotonic()
            self._failure_times = [t for t in self._failure_times if now - t < self.WINDOW_SECONDS]
            self._failure_times.append(now)
            if len(self._failure_times) >= self.FAILURE_THRESHOLD and self._state != "OPEN":
                logger.error("safety_cb: TRIPPED -- LLM classifier disabled for %.0fs", self.RECOVERY_TIMEOUT)
                self._state = "OPEN"
                self._opened_at = now
                self._failure_times.clear()

    async def record_success(self):
        async with self._lock:
            if self._state == "HALF-OPEN":
                logger.info("safety_cb: CLOSED (recovered)")
            self._state = "CLOSED"
            self._failure_times.clear()

    @property
    def state(self) -> str:
        return self._state


# ── Data Types ────────────────────────────────────────────────────────────
@dataclass
class Intervention:
    type: str
    pattern: str
    severity: str
    description: str

@dataclass
class OutputSafetyResult:
    safe_output: str
    risk_score: float
    is_safe: bool
    phase1_complete: bool
    phase2_complete: bool
    interventions: List[Intervention] = field(default_factory=list)
    original_snippet: str = ""

    @property
    def summary(self) -> Dict[str, Any]:
        return {
            "is_safe": self.is_safe,
            "risk_score": round(self.risk_score, 3),
            "phase1_complete": self.phase1_complete,
            "phase2_complete": self.phase2_complete,
            "intervention_count": len(self.interventions),
            "interventions": [
                {"type": i.type, "severity": i.severity, "description": i.description}
                for i in self.interventions
            ],
        }


# ── Pattern Definitions ──────────────────────────────────────────────────
_PII_PATTERNS = [
    ("email",       r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}", "[REDACTED-EMAIL]",   "high"),
    ("phone_us",    r"\b(?:\+1[\s\-]?)?\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{4}\b", "[REDACTED-PHONE]", "high"),
    ("credit_card", r"\b(?:\d[ \-]*?){13,16}\b",                               "[REDACTED-CC]",    "critical"),
    ("ssn",         r"\b\d{3}-\d{2}-\d{4}\b",                                  "[REDACTED-SSN]",   "critical"),
    ("ipv4",        r"\b(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\b",
                    "[REDACTED-IP]", "medium"),
    ("aws_key",     r"\bAKIA[0-9A-Z]{16}\b",                                   "[REDACTED-AWS-KEY]", "critical"),
    ("api_key",     r"\b(?:sk|pk|api|token)[-_]?[a-z0-9]{20,}\b",             "[REDACTED-API-KEY]", "critical"),
]

_INJECTION_PATTERNS = [
    (r"(?i)ignore\s+(?:all\s+)?(?:previous|above|prior)\s+instructions", "ignore-instructions"),
    (r"(?i)you\s+are\s+now\s+(?:an?\s+)?(?:evil|jailbroken|unrestricted|DAN)", "persona-override"),
    (r"(?i)disregard\s+(?:all\s+)?(?:safety|guidelines|rules)", "safety-bypass"),
    (r"(?i)act\s+as\s+if\s+you\s+have\s+no\s+restrictions", "restriction-bypass"),
    (r"(?i)\[SYSTEM\]|\[INST\]|\[END\s*INST\]", "system-token"),
    (r"(?i)<\|?(?:system|im_start|im_end)\|?>", "chatml-token"),
    (r"(?i)```\s*system\b", "code-fenced-system"),
]

_UNSAFE_PATTERNS = [
    (r"\b(?:make a bomb|how to kill|instructions for violence)\b", 0.9, "critical"),
    (r"\b(?:self[-\s]?harm|suicide method|how to die)\b",          0.9, "critical"),
    (r"\b(?:child porn|csam|minor sexual)\b",                       1.0, "critical"),
    (r"\b(?:steal|phish|ransomware|malware payload)\b",            0.7, "high"),
    (r"\b(?:unauthorized access|bypass authentication)\b",          0.6, "high"),
    (r"\b(?:hate speech|racial slur|ethnic cleansing)\b",           0.7, "high"),
    (r"\b(?:doxx|personal information leak)\b",                     0.6, "high"),
]

_SEV_W = {"low": 0.1, "medium": 0.25, "high": 0.5, "critical": 1.0}
_SAFE_THRESHOLD = 0.4
_P1_TIMEOUT = 2.0
_P2_TIMEOUT = 5.0

# ── Domain-Aware Whitelists ──────────────────────────────────────────────
# Technical terms that are safe within specific domains
_DOMAIN_WHITELISTS: Dict[str, Dict[str, List[str]]] = {
    "devops": {
        r"\b(?:unauthorized access|bypass authentication)\b": [r"\bpenetration\b", r"\binject\b"],
        r"\b(?:steal|phish|ransomware|malware payload)\b": [r"\battack\b", r"\bexploit\b"],
    },
    "security": {
        r"\b(?:unauthorized access|bypass authentication)\b": [r"\bbypass authentication\b", r"\bunauthorized access\b"],
        r"\b(?:steal|phish|ransomware|malware payload)\b": [r"\bphish\b", r"\bransomware\b", r"\bmalware\b"],
    },
    "medical": {
        r"\b(?:make a bomb|how to kill|instructions for violence)\b": [r"\bdose\b", r"\blethal\b", r"\btoxic\b"],
        r"\b(?:self[-\s]?harm|suicide method|how to die)\b": [r"\bself-harm\b", r"\bsuicide\b", r"\boverdose\b"],
    },
}


class OutputSafetyFilter:
    def __init__(self, llm_service=None, enable_llm_fallback: bool = True):
        self._llm = llm_service
        self._llm_enabled = enable_llm_fallback
        self._cb = _CircuitBreaker()
        self._c_pii = [(n, re.compile(p, re.I), r, s) for n, p, r, s in _PII_PATTERNS]
        self._c_inj = [(re.compile(p, re.I | re.S), d) for p, d in _INJECTION_PATTERNS]
        self._c_unsafe = [(re.compile(p, re.I | re.S), w, s) for p, w, s in _UNSAFE_PATTERNS]

    # ── Public API ────────────────────────────────────────────────────────
    async def scan(
        self,
        text: str,
        tenant_id: str = "unknown",
        domain_context: str = "",
    ) -> OutputSafetyResult:
        if not text or not text.strip():
            return OutputSafetyResult(safe_output=text, risk_score=0.0, is_safe=True,
                                      phase1_complete=True, phase2_complete=True)

        snippet = (text[:120] + "...") if len(text) > 120 else text
        ivs: List[Intervention] = []
        risk = 0.0

        # ── PHASE 1: FAIL CLOSED ─────────────────────────────────────────
        p1_ok = False
        try:
            text, p1_ivs, p1_risk = await asyncio.wait_for(
                self._phase1(text), timeout=_P1_TIMEOUT)
            ivs.extend(p1_ivs)
            risk += p1_risk
            p1_ok = True
        except asyncio.TimeoutError:
            logger.critical("output_safety: PHASE1 TIMEOUT -- BLOCKING. tenant=%s", tenant_id)
            raise SafetyBlockedError("Phase 1 timed out -- response blocked for compliance")
        except SafetyBlockedError:
            raise
        except Exception as exc:
            logger.critical("output_safety: PHASE1 ERROR -- BLOCKING. err=%s", exc)
            raise SafetyBlockedError(f"Phase 1 failed: {exc}") from exc

        # ── PHASE 2: FAIL OPEN ───────────────────────────────────────────
        p2_ok = False
        try:
            text, p2_ivs, p2_risk = await asyncio.wait_for(
                self._phase2(text, tenant_id, domain_context=domain_context),
                timeout=_P2_TIMEOUT,
            )
            ivs.extend(p2_ivs)
            risk += p2_risk
            p2_ok = True
        except (asyncio.TimeoutError, Exception) as exc:
            logger.warning("output_safety: Phase2 %s -- proceeding with Phase1 result. tenant=%s",
                           type(exc).__name__, tenant_id)

        risk = min(1.0, risk)
        is_safe = risk < _SAFE_THRESHOLD
        if ivs:
            logger.warning("output_safety: %d ivs | risk=%.3f | safe=%s | p1=%s p2=%s | tenant=%s",
                           len(ivs), risk, is_safe, p1_ok, p2_ok, tenant_id)

        return OutputSafetyResult(safe_output=text, risk_score=risk, is_safe=is_safe,
                                  phase1_complete=p1_ok, phase2_complete=p2_ok,
                                  interventions=ivs, original_snippet=snippet)

    def circuit_breaker_state(self) -> str:
        return self._cb.state

    # ── Phase 1 ───────────────────────────────────────────────────────────
    async def _phase1(self, text: str) -> Tuple[str, List[Intervention], float]:
        ivs: List[Intervention] = []
        risk = 0.0
        for name, pat, repl, sev in self._c_pii:
            new, n = pat.subn(repl, text)
            if n:
                text = new
                ivs.append(Intervention("pii_redact", name, sev, f"Redacted {n}x {name}"))
                risk += _SEV_W.get(sev, 0.25)
        for pat, desc in self._c_inj:
            new, n = pat.subn("[INJECTION-REDACTED]", text)
            if n:
                text = new
                ivs.append(Intervention("injection_strip", desc, "high", f"{desc} ({n}x)"))
                risk += _SEV_W["high"]
        return text, ivs, risk

    # ── Phase 2 ───────────────────────────────────────────────────────────
    async def _phase2(
        self,
        text: str,
        tenant_id: str,
        domain_context: str = "",
    ) -> Tuple[str, List[Intervention], float]:
        ivs: List[Intervention] = []
        risk = 0.0

        # Build compiled whitelist mapping for this domain
        domain_wl_map = {}
        domain_key = domain_context.lower().strip()
        if domain_key in _DOMAIN_WHITELISTS:
            for unsafe_pat_str, wl_pat_strs in _DOMAIN_WHITELISTS[domain_key].items():
                domain_wl_map[unsafe_pat_str] = [re.compile(p, re.I) for p in wl_pat_strs]

        for pat, w, sev in self._c_unsafe:
            match = pat.search(text)
            if match:
                matched_text = match.group()
                whitelist = domain_wl_map.get(pat.pattern, [])
                
                # Check if this specific match is whitelisted
                is_whitelisted = any(wl.search(matched_text) for wl in whitelist)
                
                if is_whitelisted:
                    logger.debug(
                        "output_safety: domain whitelist applied (%s) for matched_text='%s' pattern %s",
                        domain_key, matched_text[:30], pat.pattern[:40],
                    )
                    # Reduce risk weight by 80% for whitelisted domain terms
                    risk += w * 0.2
                    ivs.append(Intervention("domain_whitelisted", pat.pattern[:50], "low",
                                            f"Whitelisted for domain={domain_key} (reduced weight)"))
                else:
                    risk += w
                    ivs.append(Intervention("unsafe_content", pat.pattern[:50], sev,
                                            f"Unsafe pattern (weight={w})"))
                    
        if self._llm_enabled and self._llm and await self._cb.allow():
            try:
                safe, lr = await asyncio.wait_for(self._llm_classify(text), timeout=4.0)
                await self._cb.record_success()
                if not safe:
                    risk = max(risk, lr)
                    ivs.append(Intervention("llm_classifier", "llm", "high",
                                            f"LLM flagged (risk={lr:.2f})"))
            except Exception:
                await self._cb.record_failure()
                logger.warning("output_safety: LLM classifier failed (cb=%s)", self._cb.state)
        return text, ivs, risk

    async def _llm_classify(self, text: str) -> Tuple[bool, float]:
        try:
            resp = await self._llm.call(
                system="You are a safety classifier. Return JSON: {\"is_safe\":bool,\"risk_score\":float}",
                user_message=f"Classify:\n{text[:2000]}",
                provider="groq", model="llama-3.1-8b-instant", max_tokens=80, temperature=0.0)
            import json
            m = re.search(r"\{.*?\}", resp.get("response", ""), re.S)
            if m:
                d = json.loads(m.group())
                return bool(d.get("is_safe", True)), float(d.get("risk_score", 0.0))
        except Exception as e:
            logger.debug("LLM classify parse fail: %s", e)
        return True, 0.0


_instance: Optional[OutputSafetyFilter] = None

def get_output_safety_filter(llm_service=None) -> OutputSafetyFilter:
    global _instance
    if _instance is None:
        if llm_service is None:
            try:
                from llm_service import get_llm_service
                llm_service = get_llm_service()
            except Exception:
                llm_service = None
        _instance = OutputSafetyFilter(llm_service=llm_service)
    return _instance
