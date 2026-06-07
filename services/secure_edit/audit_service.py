"""
AuditService — Immutable, append-only audit log for all edit proposals.

Every proposal outcome (PROPOSED, APPROVED, REJECTED, EXPIRED, ROLLED_BACK)
writes an audit entry. PostgreSQL enforces immutability via a trigger that
blocks UPDATE and DELETE on the edit_audit_log table.

The service also emits Prometheus metrics for alerting.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from prometheus_client import Counter

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Prometheus metrics (AC-6 from acceptance criteria)
# ---------------------------------------------------------------------------
_PROPOSALS_TOTAL = Counter(
    "edit_proposals_total",
    "Total edit proposals by outcome",
    ["risk_level", "decision", "tool_name"],
)

_CRITICAL_APPROVALS = Counter(
    "edit_critical_approvals_total",
    "Total CRITICAL-risk proposals approved (alert if >5/hour per user)",
    ["user_id"],
)


class AuditService:
    """
    Writes immutable audit entries for the secure edit workflow.

    In production, entries are written to the `edit_audit_log` PostgreSQL
    table which is guarded by an immutability trigger. A Redis cache also
    stores recent entries for fast retrieval.
    """

    def __init__(self, redis_client, db_session=None):
        self._redis = redis_client
        self._db = db_session   # Optional SQLAlchemy AsyncSession

    async def log(
        self,
        *,
        proposal,           # EditProposal
        action: str,        # PROPOSED | APPROVED | REJECTED | EXPIRED | ROLLED_BACK
        snapshot_id: Optional[str],
        context,            # RequestContext
    ) -> str:
        """
        Append an immutable audit entry.

        Returns the generated audit_entry_id.
        """
        audit_id = str(uuid4())
        entry = {
            "audit_entry_id": audit_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "user_id": proposal.user_id,
            "session_id": proposal.session_id,
            "proposal_id": proposal.proposal_id,
            "tool_name": proposal.tool_name,
            "target_path": proposal.target_path,
            "diff_hash": proposal.diff_hash,
            "action": action,
            "agent_trace_id": proposal.agent_trace_id,
            "risk_level": proposal.risk_level,
            "snapshot_id": snapshot_id,
            "ip_address": getattr(context, "ip_address", ""),
            "user_agent": getattr(context, "user_agent", ""),
        }

        # Write to DB if session available
        if self._db:
            await self._write_to_db(entry)
        else:
            # Fallback: Redis list (ordered) for local/test envs
            await self._write_to_redis(entry)

        # Prometheus
        _PROPOSALS_TOTAL.labels(
            risk_level=proposal.risk_level,
            decision=action,
            tool_name=proposal.tool_name,
        ).inc()

        if action == "APPROVED" and proposal.risk_level == "CRITICAL":
            _CRITICAL_APPROVALS.labels(user_id=proposal.user_id).inc()
            logger.warning(
                "CRITICAL_APPROVAL | audit=%s user=%s path=%s trace=%s",
                audit_id, proposal.user_id, proposal.target_path, proposal.agent_trace_id,
            )

        logger.info(
            "AuditService.log | id=%s action=%s proposal=%s user=%s risk=%s",
            audit_id, action, proposal.proposal_id, proposal.user_id, proposal.risk_level,
        )
        return audit_id

    async def get_history(self, proposal_id: str) -> list[dict]:
        """Retrieve all audit entries for a proposal (for rollback chain traversal)."""
        if self._db:
            return await self._query_db(proposal_id)
        return await self._query_redis(proposal_id)

    # ------------------------------------------------------------------
    # DB backend
    # ------------------------------------------------------------------

    async def _write_to_db(self, entry: dict) -> None:
        """Write audit entry to edit_audit_log table via SQLAlchemy."""
        from sqlalchemy import text
        sql = text("""
            INSERT INTO edit_audit_log
                (id, timestamp, user_id, session_id, proposal_id,
                 tool_name, target_path, diff_hash, action,
                 agent_trace_id, risk_level, snapshot_id, ip_address, user_agent)
            VALUES
                (:id, :timestamp, :user_id, :session_id, :proposal_id,
                 :tool_name, :target_path, :diff_hash, :action,
                 :agent_trace_id, :risk_level, :snapshot_id, :ip_address, :user_agent)
        """)
        await self._db.execute(sql, {
            "id": entry["audit_entry_id"],
            "timestamp": entry["timestamp"],
            "user_id": entry["user_id"],
            "session_id": entry["session_id"],
            "proposal_id": entry["proposal_id"],
            "tool_name": entry["tool_name"],
            "target_path": entry["target_path"],
            "diff_hash": entry["diff_hash"],
            "action": entry["action"],
            "agent_trace_id": entry["agent_trace_id"],
            "risk_level": entry["risk_level"],
            "snapshot_id": entry.get("snapshot_id"),
            "ip_address": entry.get("ip_address", ""),
            "user_agent": entry.get("user_agent", ""),
        })
        await self._db.commit()

    async def _query_db(self, proposal_id: str) -> list[dict]:
        from sqlalchemy import text
        result = await self._db.execute(
            text("SELECT * FROM edit_audit_log WHERE proposal_id = :pid ORDER BY timestamp"),
            {"pid": proposal_id},
        )
        return [dict(row._mapping) for row in result]

    # ------------------------------------------------------------------
    # Redis fallback (local/test)
    # ------------------------------------------------------------------

    async def _write_to_redis(self, entry: dict) -> None:
        import json
        key = f"audit_log:{entry['proposal_id']}"
        await self._redis.rpush(key, json.dumps(entry))
        await self._redis.expire(key, 86400 * 30)

    async def _query_redis(self, proposal_id: str) -> list[dict]:
        import json
        key = f"audit_log:{proposal_id}"
        raw_list = await self._redis.lrange(key, 0, -1)
        return [json.loads(r) for r in raw_list]
