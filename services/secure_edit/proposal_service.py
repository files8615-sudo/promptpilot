"""
ProposalService — Creates, stores, retrieves, and expires EditProposals.

Lifecycle:
  1. Agent calls create_proposal() → proposal stored as PENDING in Redis with TTL.
  2. WebSocket push notifies the connected client (EDIT_APPROVAL_REQUIRED).
  3. User accepts or rejects → client sends EDIT_APPROVAL_RESPONSE.
  4. execute_approved() validates, snapshots, writes, and audits.
  5. reject() or expiry → audit entry written, proposal tombstoned.
"""
from __future__ import annotations

import json
import logging
import difflib
from datetime import datetime, timezone, timedelta
from pathlib import Path
from uuid import uuid4
from typing import Optional

from .models import EditProposal, ToolCall, RequestContext, WriteResult
from .path_jail import PathJail, SecurityError
from .authorization import AuthorizationService, AuthorizationError

logger = logging.getLogger(__name__)

_PROPOSAL_TTL_SECONDS = 90
_PENDING_KEY_PREFIX = "edit_proposal:pending:"
_USED_KEY_PREFIX = "edit_proposal:used:"


class ProposalExpiredError(Exception):
    pass


class ProposalNotFoundError(Exception):
    pass


class SessionMismatchError(PermissionError):
    pass


class ProposalService:
    """
    Orchestrates the full lifecycle of secure edit proposals.

    Requires a Redis client (async) and a WebSocket manager that can push
    JSON messages to a specific session_id.
    """

    def __init__(self, redis_client, ws_manager, auth_service: Optional[AuthorizationService] = None):
        self._redis = redis_client
        self._ws = ws_manager
        self._auth = auth_service or AuthorizationService()

    # ------------------------------------------------------------------
    # Phase 1-2: Create proposal and notify UI
    # ------------------------------------------------------------------

    async def create_proposal(
        self,
        tool_call: ToolCall,
        context: RequestContext,
        *,
        existing_content: Optional[bytes] = None,
    ) -> EditProposal:
        """
        Create an EditProposal for a tool call and push it to the approval UI.

        The agent MUST await this and then wait for execute_approved() to be
        called before any file mutation occurs. Nothing is written here.
        """
        # 1. Path jail validation
        jail = PathJail(context.workspace_root)
        safe_path = jail.validate(tool_call.target_path, operation=tool_call.tool_name)

        # 2. Build unified diff for display
        diff = self._compute_diff(tool_call, safe_path, existing_content)

        # 3. Classify risk
        risk = self._auth.classify_risk(tool_call.tool_name, str(safe_path))

        # 4. Construct immutable proposal
        proposal = EditProposal(
            proposal_id=str(uuid4()),
            user_id=context.user_id,
            session_id=context.session_id,
            tool_name=tool_call.tool_name,
            target_path=str(safe_path),
            diff_unified=diff,
            diff_hash=EditProposal.compute_hash(diff),
            scope_tokens=tuple(context.user_scopes),
            risk_level=risk,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=_PROPOSAL_TTL_SECONDS),
            agent_trace_id=context.trace_id,
            requires_mfa=risk in ("HIGH", "CRITICAL"),
        )

        # 5. Early authorization check (fail fast before bothering user)
        try:
            await self._auth.check(
                proposal,
                user_role=context.user_role,
                mfa_verified=context.mfa_verified,
            )
        except AuthorizationError as exc:
            logger.warning("create_proposal: early authz FAILED | %s", exc)
            raise

        # 6. Persist to Redis with TTL
        await self._store_pending(proposal)

        # 7. Push approval request to connected WebSocket client
        await self._push_approval_request(proposal)

        logger.info(
            "EditProposal CREATED | id=%s user=%s tool=%s path=%s risk=%s",
            proposal.proposal_id, proposal.user_id,
            proposal.tool_name, proposal.target_path, proposal.risk_level,
        )
        return proposal

    # ------------------------------------------------------------------
    # Phase 3: User approval response handler (called by WebSocket route)
    # ------------------------------------------------------------------

    async def handle_approval_response(
        self,
        proposal_id: str,
        decision: str,   # "APPROVED" | "REJECTED"
        session_token: str,
        context: RequestContext,
    ) -> Optional[WriteResult]:
        """
        Process the user's approval decision.

        Returns WriteResult if APPROVED and write succeeds, else None.
        """
        if decision == "REJECTED":
            await self._reject(proposal_id, context)
            return None
        elif decision == "APPROVED":
            return await self.execute_approved(proposal_id, session_token, context)
        else:
            raise ValueError(f"Unknown decision: {decision!r}")

    # ------------------------------------------------------------------
    # Phase 4: Execute an approved proposal
    # ------------------------------------------------------------------

    async def execute_approved(
        self,
        proposal_id: str,
        session_token: str,
        context: RequestContext,
    ) -> WriteResult:
        """
        Execute a proposal that the user has approved.

        Guards (in order):
          1. Proposal exists and is PENDING (not used/expired)
          2. Not expired (90-second TTL)
          3. Session binding matches
          4. diff_hash integrity (tamper detection)
          5. RBAC re-check (server-side, at execution time)
          6. Pre-write snapshot
          7. Atomic write
          8. Audit log commit
        """
        from .snapshot_service import SnapshotService
        from .atomic_write import AtomicWriteService
        from .audit_service import AuditService

        # Guard 1: existence
        proposal = await self._get_pending(proposal_id)

        # Guard 2: expiry
        if proposal.is_expired():
            await self._expire(proposal, context)
            raise ProposalExpiredError(
                f"Proposal {proposal_id} expired at {proposal.expires_at.isoformat()}"
            )

        # Guard 3: session binding
        if proposal.session_id != context.session_id:
            logger.warning(
                "SESSION_MISMATCH | proposal_session=%s request_session=%s",
                proposal.session_id, context.session_id,
            )
            raise SessionMismatchError(
                f"Proposal {proposal_id} is bound to session {proposal.session_id!r}, "
                f"not {context.session_id!r}"
            )

        # Guard 4: diff integrity
        proposal.verify_integrity()

        # Guard 5: RBAC re-check at execution time
        await self._auth.check(
            proposal,
            user_role=context.user_role,
            mfa_verified=context.mfa_verified,
        )

        # Guard 6: pre-write snapshot
        snapshot_svc = SnapshotService(self._redis)
        snapshot_id = await snapshot_svc.snapshot(Path(proposal.target_path), proposal_id)

        # Guard 7: atomic write
        write_svc = AtomicWriteService()
        result_path, bytes_written, content_hash = await write_svc.execute(proposal)

        # Guard 8: audit
        audit_svc = AuditService(self._redis)
        audit_id = await audit_svc.log(
            proposal=proposal,
            action="APPROVED",
            snapshot_id=snapshot_id,
            context=context,
        )

        # Tombstone the proposal so it cannot be replayed
        await self._tombstone(proposal_id)

        logger.info(
            "EditProposal EXECUTED | id=%s user=%s path=%s bytes=%d audit=%s",
            proposal_id, context.user_id, result_path, bytes_written, audit_id,
        )
        return WriteResult(
            proposal_id=proposal_id,
            target_path=str(result_path),
            bytes_written=bytes_written,
            content_hash=content_hash,
            snapshot_id=snapshot_id,
            audit_entry_id=audit_id,
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _compute_diff(
        self,
        tool_call: ToolCall,
        safe_path: Path,
        existing_content: Optional[bytes],
    ) -> str:
        """Generate a unified diff between current file content and proposed change."""
        if tool_call.patch:
            return tool_call.patch  # Agent provided the diff directly

        old_lines = []
        if existing_content is not None:
            old_lines = existing_content.decode("utf-8", errors="replace").splitlines(keepends=True)
        elif safe_path.exists():
            old_lines = safe_path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)

        new_lines = tool_call.content.splitlines(keepends=True)
        rel = str(safe_path)
        diff_lines = difflib.unified_diff(
            old_lines, new_lines,
            fromfile=f"a/{rel}", tofile=f"b/{rel}",
            lineterm="",
        )
        return "\n".join(diff_lines)

    async def _store_pending(self, proposal: EditProposal) -> None:
        key = f"{_PENDING_KEY_PREFIX}{proposal.proposal_id}"
        data = {
            "proposal_id": proposal.proposal_id,
            "user_id": proposal.user_id,
            "session_id": proposal.session_id,
            "tool_name": proposal.tool_name,
            "target_path": proposal.target_path,
            "diff_unified": proposal.diff_unified,
            "diff_hash": proposal.diff_hash,
            "scope_tokens": list(proposal.scope_tokens),
            "risk_level": proposal.risk_level,
            "expires_at": proposal.expires_at.isoformat(),
            "agent_trace_id": proposal.agent_trace_id,
            "requires_mfa": proposal.requires_mfa,
        }
        await self._redis.setex(key, _PROPOSAL_TTL_SECONDS + 10, json.dumps(data))

    async def _get_pending(self, proposal_id: str) -> EditProposal:
        key = f"{_PENDING_KEY_PREFIX}{proposal_id}"
        raw = await self._redis.get(key)
        if not raw:
            # Check tombstone
            used_key = f"{_USED_KEY_PREFIX}{proposal_id}"
            if await self._redis.exists(used_key):
                raise ProposalNotFoundError(
                    f"Proposal {proposal_id} has already been used (replay prevented)"
                )
            raise ProposalNotFoundError(f"Proposal {proposal_id} not found")
        data = json.loads(raw)
        return EditProposal(
            proposal_id=data["proposal_id"],
            user_id=data["user_id"],
            session_id=data["session_id"],
            tool_name=data["tool_name"],
            target_path=data["target_path"],
            diff_unified=data["diff_unified"],
            diff_hash=data["diff_hash"],
            scope_tokens=tuple(data["scope_tokens"]),
            risk_level=data["risk_level"],
            expires_at=datetime.fromisoformat(data["expires_at"]),
            agent_trace_id=data["agent_trace_id"],
            requires_mfa=data["requires_mfa"],
        )

    async def _tombstone(self, proposal_id: str) -> None:
        """Remove PENDING key and set USED tombstone to prevent replay."""
        await self._redis.delete(f"{_PENDING_KEY_PREFIX}{proposal_id}")
        await self._redis.setex(f"{_USED_KEY_PREFIX}{proposal_id}", 86400 * 30, "1")

    async def _reject(self, proposal_id: str, context: RequestContext) -> None:
        from .audit_service import AuditService
        proposal = await self._get_pending(proposal_id)
        audit_svc = AuditService(self._redis)
        await audit_svc.log(proposal=proposal, action="REJECTED", snapshot_id=None, context=context)
        await self._tombstone(proposal_id)
        logger.info("EditProposal REJECTED | id=%s user=%s", proposal_id, context.user_id)

    async def _expire(self, proposal: EditProposal, context: RequestContext) -> None:
        from .audit_service import AuditService
        audit_svc = AuditService(self._redis)
        await audit_svc.log(proposal=proposal, action="EXPIRED", snapshot_id=None, context=context)
        await self._tombstone(proposal.proposal_id)

    async def _push_approval_request(self, proposal: EditProposal) -> None:
        """Push the approval request to the WebSocket client."""
        message = {
            "event": "EDIT_APPROVAL_REQUIRED",
            "proposal_id": proposal.proposal_id,
            "tool_name": proposal.tool_name,
            "target_path": proposal.target_path,
            "diff_unified": proposal.diff_unified,
            "risk_level": proposal.risk_level,
            "requires_mfa": proposal.requires_mfa,
            "expires_at": proposal.expires_at.isoformat(),
            "agent_trace_id": proposal.agent_trace_id,
        }
        try:
            await self._ws.send_to_session(proposal.session_id, message)
        except Exception as exc:
            logger.error(
                "Failed to push approval request to session %s: %s",
                proposal.session_id, exc,
            )
            raise RuntimeError(
                f"Cannot deliver approval request to session {proposal.session_id}: {exc}"
            ) from exc
