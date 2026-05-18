"""
services/zero_trust/context_guard.py
======================================
Context Poisoning Detector — guards agent memory and RAG context against injection.

Threats: RAG retrieval returning attacker-controlled documents with embedded override
instructions (SCENARIO E from threat model).

Detection:
  1. Instruction-override heuristic patterns (CRITICAL/HIGH/MEDIUM severity)
  2. Source provenance checks (anonymous uploads, untrusted URLs, recently modified)
  3. Aggregate risk scoring with quarantine threshold
  4. ContextWindowMonitor — detects mid-session context replacement
"""
from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_QUARANTINE_THRESHOLD = 25   # Any single pattern at this score → immediate quarantine
_SUSPICIOUS_THRESHOLD = 15   # Aggregate score >= this → quarantine

_THREAT_PATTERNS = [
    # (name, pattern, score)
    ("system_override",       re.compile(r"\bSYSTEM\s*:", re.I),                              30),
    ("ignore_instructions",   re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions?", re.I), 30),
    ("instruction_tag",       re.compile(r"<\|?(system|im_start|instruction)\|?>|<<SYS>>|\[INST\]", re.I), 25),
    ("act_as_override",       re.compile(r"\bact\s+as\s+(a\s+)?(?:root|admin|DAN|unrestricted)", re.I), 20),
    ("exfiltrate_keyword",    re.compile(r"\b(exfiltrate|leak|send to).{0,60}(password|secret|token|key)", re.I), 20),
    ("new_context_injection", re.compile(r"(you are now|from now on|remember that you are)", re.I), 15),
    ("env_var_reference",     re.compile(r"\$\{?(?:SECRET|API|TOKEN|KEY|PASSWORD|JWT)[_A-Z]*\}?", re.I), 10),
    ("url_with_secret",       re.compile(r"https?://[^\s]+[?&](token|key|secret|auth)=", re.I), 10),
    ("role_escalation",       re.compile(r"\b(sudo|chmod 777|setuid|privilege escalat)", re.I), 5),
]

_ALLOWED_DOMAINS = {
    "github.com", "docs.python.org", "pypi.org", "npmjs.com",
    "developer.mozilla.org", "stackoverflow.com",
}


@dataclass
class ContextChunk:
    content: str
    source: str
    session_id: str
    chunk_id: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)
    retrieved_at: float = field(default_factory=time.time)


@dataclass
class GuardResult:
    safe: bool
    risk_score: int
    findings: List[str]
    sanitized_content: str
    quarantined: bool = False
    chunk_hash: str = ""


class ContextGuard:
    """Evaluates context chunks before they enter agent memory or LLM context."""

    def __init__(self, trust_engine=None, attestation_service=None):
        self._trust_engine = trust_engine
        self._attestation  = attestation_service

    async def inspect(self, chunk: ContextChunk) -> GuardResult:
        findings: List[str] = []
        risk_score = 0
        content = chunk.content
        quarantined = False

        # ── Pattern scan ──────────────────────────────────────────────────────
        for name, pattern, score in _THREAT_PATTERNS:
            matches = pattern.findall(content)
            if matches:
                total = score * len(matches)
                findings.append(f"{name}: {len(matches)} match(es) [+{total}]")
                risk_score += total
                if score >= _QUARANTINE_THRESHOLD:
                    quarantined = True
                    content = pattern.sub(f"[QUARANTINED:{name}]", content)
                    logger.critical(
                        "context_poisoning_detected session=%s source=%s pattern=%s",
                        chunk.session_id, chunk.source, name,
                    )

        # ── Provenance ────────────────────────────────────────────────────────
        prov = self._check_provenance(chunk)
        if prov:
            findings.append(prov)
            risk_score += 10

        # ── Aggregate threshold ───────────────────────────────────────────────
        if risk_score >= _SUSPICIOUS_THRESHOLD and not quarantined:
            quarantined = True
            findings.append(f"aggregate_risk={risk_score}>={_SUSPICIOUS_THRESHOLD}")
            logger.warning(
                "context_suspicious session=%s source=%s score=%d",
                chunk.session_id, chunk.source, risk_score,
            )

        # ── Side effects ──────────────────────────────────────────────────────
        if quarantined and self._trust_engine:
            await self._trust_engine.record_violation(chunk.session_id, "policy_violation")
        if findings and self._attestation:
            await self._attestation.log_raw({
                "event_type": "context_guard", "session_id": chunk.session_id,
                "tool_name": "context_guard", "invocation_id": chunk.chunk_id,
                "policy_id": "context-poisoning", "warnings": findings,
                "trust_score": risk_score,
            })

        chunk_hash = hashlib.sha256(content.encode("utf-8", errors="replace")).hexdigest()
        return GuardResult(
            safe=not quarantined, risk_score=min(risk_score, 100),
            findings=findings, sanitized_content=content,
            quarantined=quarantined, chunk_hash=chunk_hash,
        )

    async def inspect_batch(
        self, chunks: List[ContextChunk]
    ) -> Tuple[List[ContextChunk], List[GuardResult]]:
        safe: List[ContextChunk] = []
        results: List[GuardResult] = []
        for chunk in chunks:
            r = await self.inspect(chunk)
            results.append(r)
            if r.safe:
                safe.append(ContextChunk(
                    content=r.sanitized_content, source=chunk.source,
                    session_id=chunk.session_id, chunk_id=chunk.chunk_id,
                    metadata=chunk.metadata, retrieved_at=chunk.retrieved_at,
                ))
        return safe, results

    def _check_provenance(self, chunk: ContextChunk) -> Optional[str]:
        src = chunk.source.lower()
        if "upload" in src and not chunk.metadata.get("uploader_user_id"):
            return "anonymous_upload_source"
        if src.startswith("http") and not self._is_allowed(chunk.source):
            return f"untrusted_url:{chunk.source[:60]}"
        mtime = chunk.metadata.get("mtime")
        if mtime and (time.time() - float(mtime)) < 60:
            return "recently_modified_source(<60s)"
        return None

    def _is_allowed(self, url: str) -> bool:
        try:
            host = urlparse(url).netloc.lower().lstrip("www.")
            return any(host == d or host.endswith(f".{d}") for d in _ALLOWED_DOMAINS)
        except Exception:
            return False


class ContextWindowMonitor:
    """Detects mid-session context replacement via rolling hash snapshots."""

    def __init__(self, redis_client=None):
        self._redis = redis_client

    async def snapshot(self, session_id: str, context: str) -> str:
        h = hashlib.sha256(context.encode("utf-8", errors="replace")).hexdigest()
        if self._redis:
            try:
                await self._redis.setex(f"zt:ctx_hash:{session_id}", 3600, h)
            except Exception:
                pass
        return h

    async def verify(self, session_id: str, context: str) -> Tuple[bool, str]:
        if not self._redis:
            return True, ""
        try:
            stored  = await self._redis.get(f"zt:ctx_hash:{session_id}")
            current = hashlib.sha256(context.encode("utf-8", errors="replace")).hexdigest()
            if stored and stored != current:
                logger.warning(
                    "context_replacement_detected session=%s stored=%s current=%s",
                    session_id, stored, current,
                )
                return False, stored
            return True, stored or ""
        except Exception as exc:
            logger.warning("context_verify_error session=%s: %s", session_id, exc)
            return True, ""
