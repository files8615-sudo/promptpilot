"""
services/zero_trust/rollback.py
==================================
Session Rollback Coordinator — LIFO reversal of tool side-effects.

Rollback tiers:
  1. File-level  → delegates to secure_edit SnapshotService per invocation
  2. Session     → LIFO reversal of all writes in the session (last 50 / 24h)
  3. Memory      → timestamp-based vector store rollback (delegates to RAG service)

Rollback is MFA-gated and produces an attestation record for every reversal.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_MAX_ROLLBACK_DEPTH = int(50)
_MAX_ROLLBACK_AGE_S = int(86400)  # 24h


@dataclass
class RollbackEntry:
    """One reversible tool side-effect stored in the session's rollback stack."""
    invocation_id: str
    tool_name: str
    snapshot_id: Optional[str]     # secure_edit snapshot ref (for file ops)
    target_path: Optional[str]
    timestamp: float
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class RollbackResult:
    success: bool
    invocations_reversed: int
    errors: List[str] = field(default_factory=list)
    audit_ids: List[str] = field(default_factory=list)


class SessionRollbackCoordinator:
    """
    Maintains a per-session LIFO rollback stack in Redis.
    Coordinates with SnapshotService (file-level) and MemoryService (vector store).
    """

    def __init__(self, redis_client=None, snapshot_service=None, memory_service=None,
                 attestation_service=None):
        self._redis     = redis_client
        self._snapshots = snapshot_service
        self._memory    = memory_service
        self._attest    = attestation_service

    # ── Write (push side-effect onto stack) ──────────────────────────────────

    async def push(self, session_id: str, entry: RollbackEntry) -> None:
        """Record a reversible side-effect onto the session rollback stack."""
        if not self._redis:
            return
        key     = f"zt:rollback:{session_id}"
        payload = json.dumps({
            "invocation_id": entry.invocation_id,
            "tool_name":     entry.tool_name,
            "snapshot_id":   entry.snapshot_id,
            "target_path":   entry.target_path,
            "timestamp":     entry.timestamp,
            "metadata":      entry.metadata,
        })
        try:
            async with self._redis.pipeline(transaction=False) as pipe:
                pipe.zadd(key, {payload: entry.timestamp})
                pipe.expire(key, _MAX_ROLLBACK_AGE_S)
                # Evict entries older than 24h
                cutoff = time.time() - _MAX_ROLLBACK_AGE_S
                pipe.zremrangebyscore(key, 0, cutoff)
                # Cap to max depth
                pipe.zremrangebyrank(key, 0, -(_MAX_ROLLBACK_DEPTH + 1))
                await pipe.execute()
        except Exception as exc:
            logger.error("rollback_push_failed session=%s: %s", session_id, exc)

    # ── Rollback (LIFO) ───────────────────────────────────────────────────────

    async def rollback_session(
        self,
        session_id: str,
        *,
        invoked_by: str,
        reason: str = "manual_rollback",
        max_entries: int = _MAX_ROLLBACK_DEPTH,
    ) -> RollbackResult:
        """
        Reverse all tool side-effects in the session, LIFO order.
        Requires MFA to be verified before calling (enforced at router level).
        """
        entries = await self._pop_all(session_id, max_entries)
        if not entries:
            return RollbackResult(success=True, invocations_reversed=0)

        errors: List[str] = []
        audit_ids: List[str] = []
        reversed_count = 0

        # LIFO — newest first
        for entry in reversed(entries):
            ok, audit_id, err = await self._reverse_entry(entry, invoked_by, reason)
            if ok:
                reversed_count += 1
                if audit_id:
                    audit_ids.append(audit_id)
            else:
                errors.append(f"{entry.invocation_id}: {err}")

        logger.info(
            "session_rollback_complete session=%s reversed=%d errors=%d",
            session_id, reversed_count, len(errors),
        )
        return RollbackResult(
            success=len(errors) == 0,
            invocations_reversed=reversed_count,
            errors=errors,
            audit_ids=audit_ids,
        )

    async def rollback_single(
        self,
        session_id: str,
        invocation_id: str,
        *,
        invoked_by: str,
    ) -> RollbackResult:
        """Roll back a single specific invocation by ID."""
        entry = await self._find_entry(session_id, invocation_id)
        if not entry:
            return RollbackResult(
                success=False, invocations_reversed=0,
                errors=[f"invocation_not_found:{invocation_id}"],
            )
        ok, audit_id, err = await self._reverse_entry(entry, invoked_by, "single_rollback")
        return RollbackResult(
            success=ok, invocations_reversed=1 if ok else 0,
            errors=[] if ok else [err],
            audit_ids=[audit_id] if audit_id else [],
        )

    # ── Memory rollback ───────────────────────────────────────────────────────

    async def rollback_memory(
        self,
        session_id: str,
        since_timestamp: float,
        *,
        invoked_by: str,
    ) -> RollbackResult:
        """
        Roll back all vector store writes made after since_timestamp.
        Delegates to the injected MemoryService.
        """
        if not self._memory:
            return RollbackResult(
                success=False, invocations_reversed=0,
                errors=["memory_service_unavailable"],
            )
        try:
            count = await self._memory.rollback_since(session_id, since_timestamp)
            logger.info(
                "memory_rollback session=%s since=%.0f vectors_removed=%d",
                session_id, since_timestamp, count,
            )
            return RollbackResult(success=True, invocations_reversed=count)
        except Exception as exc:
            logger.error("memory_rollback_failed session=%s: %s", session_id, exc)
            return RollbackResult(success=False, invocations_reversed=0, errors=[str(exc)])

    # ── Internal ──────────────────────────────────────────────────────────────

    async def _reverse_entry(
        self, entry: RollbackEntry, invoked_by: str, reason: str
    ):
        """Reverse one entry. Returns (ok, audit_id, error_str)."""
        try:
            if entry.snapshot_id and self._snapshots:
                meta = await self._snapshots.restore(entry.snapshot_id)
                logger.info(
                    "snapshot_restored invocation=%s path=%s snapshot=%s",
                    entry.invocation_id, entry.target_path, entry.snapshot_id,
                )
            audit_id = ""
            if self._attest:
                await self._attest.log_raw({
                    "event_type":    "rollback",
                    "invocation_id": entry.invocation_id,
                    "tool_name":     entry.tool_name,
                    "session_id":    invoked_by,
                    "policy_id":     f"rollback:{reason}",
                })
            return True, audit_id, ""
        except Exception as exc:
            logger.error("reverse_entry_failed invocation=%s: %s", entry.invocation_id, exc)
            return False, "", str(exc)

    async def _pop_all(self, session_id: str, limit: int) -> List[RollbackEntry]:
        if not self._redis:
            return []
        key = f"zt:rollback:{session_id}"
        try:
            raw_list = await self._redis.zrange(key, 0, limit - 1)
            entries = []
            for raw in raw_list:
                try:
                    d = json.loads(raw)
                    entries.append(RollbackEntry(**d))
                except Exception:
                    pass
            return entries
        except Exception as exc:
            logger.error("rollback_pop_all_failed session=%s: %s", session_id, exc)
            return []

    async def _find_entry(
        self, session_id: str, invocation_id: str
    ) -> Optional[RollbackEntry]:
        entries = await self._pop_all(session_id, _MAX_ROLLBACK_DEPTH)
        for e in entries:
            if e.invocation_id == invocation_id:
                return e
        return None
