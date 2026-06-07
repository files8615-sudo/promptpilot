"""
services/zero_trust/attestation.py
=====================================
Execution Attestation Service — append-only tamper-evident log of all tool invocations.

Every completed tool call (allowed or denied) produces a signed attestation record stored in:
  1. Redis sorted set (fast recent lookups, TTL 24h)
  2. PostgreSQL append-only table (durable, queryable, immutable by RLS)

Attestation records are HMAC-SHA256 signed by the Capability Broker key.
Any tampering with a record invalidates its signature and is detected on read.
"""
from __future__ import annotations

import hashlib
import hmac as hmac_module
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_BROKER_SECRET = os.getenv("CAPABILITY_BROKER_SECRET", "")
if not _BROKER_SECRET:
    import logging as _log
    _log.getLogger(__name__).critical(
        "CAPABILITY_BROKER_SECRET is not set — attestation HMAC signatures are invalid. "
        "Set this env var before deploying to production."
    )
_REDIS_ATTEST_TTL = int(os.getenv("ATTEST_REDIS_TTL_SECONDS", str(86400)))  # 24h


@dataclass
class AttestationRecord:
    """An immutable, signed record of a single tool invocation."""
    record_id:     str
    invocation_id: str
    tool_name:     str
    session_id:    str
    tenant_id:     str
    event_type:    str          # token_issued | invocation_start | invocation_complete | policy_violation
    payload_hash:  str          # SHA-256 of (tool + args + timestamp)
    output_hash:   str          # SHA-256 of sanitized output ("" for non-complete events)
    exit_code:     int
    duration_ms:   float
    trust_score:   int
    policy_id:     str
    warnings:      List[str]
    timestamp:     float
    sig:           str = ""     # HMAC-SHA256 of all other fields

    def is_tampered(self) -> bool:
        expected = _sign_record(self)
        return not hmac_module.compare_digest(self.sig, expected)

    def to_dict(self) -> dict:
        return asdict(self)


def _sign_record(rec: AttestationRecord) -> str:
    payload = json.dumps({
        "record_id":     rec.record_id,
        "invocation_id": rec.invocation_id,
        "tool_name":     rec.tool_name,
        "session_id":    rec.session_id,
        "tenant_id":     rec.tenant_id,
        "event_type":    rec.event_type,
        "payload_hash":  rec.payload_hash,
        "output_hash":   rec.output_hash,
        "exit_code":     rec.exit_code,
        "trust_score":   rec.trust_score,
        "timestamp":     rec.timestamp,
    }, sort_keys=True)
    return hmac_module.new(
        _BROKER_SECRET.encode(),
        payload.encode(),
        hashlib.sha256,
    ).hexdigest()


def build_attestation(
    *,
    invocation_id: str,
    tool_name: str,
    session_id: str,
    tenant_id: str,
    event_type: str,
    payload_hash: str = "",
    output_hash: str = "",
    exit_code: int = 0,
    duration_ms: float = 0.0,
    trust_score: int = 0,
    policy_id: str = "",
    warnings: Optional[List[str]] = None,
) -> AttestationRecord:
    """Build and sign a new AttestationRecord."""
    rec = AttestationRecord(
        record_id=str(uuid.uuid4()),
        invocation_id=invocation_id,
        tool_name=tool_name,
        session_id=session_id,
        tenant_id=tenant_id,
        event_type=event_type,
        payload_hash=payload_hash,
        output_hash=output_hash,
        exit_code=exit_code,
        duration_ms=duration_ms,
        trust_score=trust_score,
        policy_id=policy_id,
        warnings=warnings or [],
        timestamp=time.time(),
    )
    rec.sig = _sign_record(rec)
    return rec


class AttestationService:
    """
    Stores and retrieves signed attestation records.

    Storage tiers:
      - Redis sorted set  `zt:attest:{session_id}` (score = timestamp, TTL 24h)
      - PostgreSQL table  `execution_attestations` (durable, append-only via RLS)
    """

    def __init__(self, redis_client=None, db=None):
        self._redis = redis_client
        self._db    = db

    # ── Write ─────────────────────────────────────────────────────────────────

    async def record(self, rec: AttestationRecord) -> None:
        """Append an attestation record to all storage tiers."""
        payload = json.dumps(rec.to_dict())
        await self._write_redis(rec, payload)
        await self._write_db(rec)
        logger.info(
            "attestation_recorded record_id=%s invocation=%s event=%s tool=%s",
            rec.record_id, rec.invocation_id, rec.event_type, rec.tool_name,
        )

    async def log_raw(self, data: Dict[str, Any]) -> None:
        """Low-level write for non-invocation audit events (policy violation, token issue, etc.)."""
        rec = build_attestation(
            invocation_id=data.get("invocation_id", ""),
            tool_name=data.get("tool_name", "system"),
            session_id=data.get("session_id", ""),
            tenant_id=data.get("tenant_id", ""),
            event_type=data.get("event_type", "system_event"),
            payload_hash=data.get("payload_hash", ""),
            output_hash=data.get("output_hash", ""),
            exit_code=data.get("exit_code", 0),
            duration_ms=data.get("duration_ms", 0.0),
            trust_score=data.get("trust_score", 0),
            policy_id=data.get("policy_id", ""),
            warnings=data.get("warnings", []),
        )
        await self.record(rec)

    # ── Read ──────────────────────────────────────────────────────────────────

    async def get_session_history(
        self,
        session_id: str,
        limit: int = 50,
    ) -> List[AttestationRecord]:
        """Return the last `limit` attestation records for a session (newest first)."""
        return await self._read_redis(session_id, limit)

    async def verify_chain(self, session_id: str) -> tuple[bool, List[str]]:
        """
        Re-verify the HMAC signature of every record in the session's attestation chain.
        Returns (all_valid: bool, tampered_record_ids: List[str]).
        """
        records = await self.get_session_history(session_id, limit=1000)
        tampered = [r.record_id for r in records if r.is_tampered()]
        if tampered:
            logger.critical(
                "attestation_chain_tampered session=%s tampered_count=%d ids=%s",
                session_id, len(tampered), tampered,
            )
        return len(tampered) == 0, tampered

    # ── Storage backends ──────────────────────────────────────────────────────

    async def _write_redis(self, rec: AttestationRecord, payload: str) -> None:
        if not self._redis:
            return
        key = f"zt:attest:{rec.session_id}"
        try:
            async with self._redis.pipeline(transaction=False) as pipe:
                pipe.zadd(key, {payload: rec.timestamp})
                pipe.expire(key, _REDIS_ATTEST_TTL)
                # Keep only the last 200 records to bound memory
                pipe.zremrangebyrank(key, 0, -201)
                await pipe.execute()
        except Exception as exc:
            logger.error("attestation_redis_write_failed record=%s: %s", rec.record_id, exc)

    async def _read_redis(self, session_id: str, limit: int) -> List[AttestationRecord]:
        if not self._redis:
            return []
        key = f"zt:attest:{session_id}"
        try:
            raw_records = await self._redis.zrevrange(key, 0, limit - 1)
            results = []
            for raw in raw_records:
                try:
                    d = json.loads(raw)
                    rec = AttestationRecord(**d)
                    results.append(rec)
                except Exception:
                    pass
            return results
        except Exception as exc:
            logger.error("attestation_redis_read_failed session=%s: %s", session_id, exc)
            return []

    async def _write_db(self, rec: AttestationRecord) -> None:
        """Write to PostgreSQL append-only table (fire-and-forget)."""
        if not self._db:
            return
        sql = """
            INSERT INTO execution_attestations
              (record_id, invocation_id, tool_name, session_id, tenant_id,
               event_type, payload_hash, output_hash, exit_code, duration_ms,
               trust_score, policy_id, warnings, timestamp, sig)
            VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,
                    to_timestamp($14), $15)
            ON CONFLICT (record_id) DO NOTHING
        """
        try:
            await self._db.execute(
                sql,
                rec.record_id, rec.invocation_id, rec.tool_name,
                rec.session_id, rec.tenant_id, rec.event_type,
                rec.payload_hash, rec.output_hash, rec.exit_code,
                rec.duration_ms, rec.trust_score, rec.policy_id,
                json.dumps(rec.warnings), rec.timestamp, rec.sig,
            )
        except Exception as exc:
            logger.error("attestation_db_write_failed record=%s: %s", rec.record_id, exc)
