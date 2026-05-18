"""
FastAPI router: Secure Edit Workflow endpoints.

Routes:
  POST /api/edits/propose                  — Agent creates an edit proposal
  POST /api/edits/{proposal_id}/approve    — User approves a proposal
  POST /api/edits/{proposal_id}/reject     — User rejects a proposal
  POST /api/edits/{proposal_id}/rollback   — Rollback an approved write
  GET  /api/edits/{proposal_id}/status     — Proposal status + audit trail

WebSocket: handled by the existing ws_manager; proposal pushes use
  ws_manager.send_to_session(session_id, message).
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Header, Request, status
from pydantic import BaseModel, Field

from dependencies import require_mfa

from services.secure_edit.models import ToolCall, RequestContext
from services.secure_edit.proposal_service import (
    ProposalService,
    ProposalExpiredError,
    ProposalNotFoundError,
    SessionMismatchError,
)
from services.secure_edit.snapshot_service import SnapshotService
from services.secure_edit.audit_service import AuditService
from services.secure_edit.authorization import AuthorizationError
from services.secure_edit.path_jail import SecurityError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/edits", tags=["secure-edit"])


# ---------------------------------------------------------------------------
# Request / response schemas
# ---------------------------------------------------------------------------

class ProposeRequest(BaseModel):
    tool_name: str = Field(..., description="e.g. file_patch, file_write, file_delete")
    target_path: str = Field(..., description="Path relative to workspace root")
    content: str = Field("", description="New file content (for file_write)")
    patch: str = Field("", description="Unified diff text (for file_patch)")
    trace_id: str = Field(..., description="Agent trace ID linking to LLM call")
    metadata: dict = Field(default_factory=dict)


class ApproveRequest(BaseModel):
    session_token: str
    mfa_token: Optional[str] = None


class RollbackRequest(BaseModel):
    mfa_token: Optional[str] = None


# ---------------------------------------------------------------------------
# Dependency: build RequestContext from JWT + request headers
# ---------------------------------------------------------------------------

async def _get_context(request: Request) -> RequestContext:
    """Extract RequestContext from JWT claims and request metadata."""
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    return RequestContext(
        user_id=str(user.get("sub", user.get("user_id", "unknown"))),
        session_id=request.headers.get("X-Session-Id", ""),
        workspace_root=request.headers.get("X-Workspace-Root", "/workspace"),
        user_scopes=user.get("scopes", []),
        user_role=user.get("role", "viewer"),
        trace_id=request.headers.get("X-Trace-Id", ""),
        ip_address=request.client.host if request.client else "",
        user_agent=request.headers.get("User-Agent", ""),
        mfa_verified=request.headers.get("X-MFA-Verified", "false").lower() == "true",
    )


def _get_proposal_service(request: Request) -> ProposalService:
    redis = request.app.state.redis
    ws_manager = request.app.state.ws_manager
    return ProposalService(redis_client=redis, ws_manager=ws_manager)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.post("/propose", status_code=status.HTTP_202_ACCEPTED)
async def propose_edit(
    body: ProposeRequest,
    request: Request,
    context: RequestContext = Depends(_get_context),
):
    """
    Agent submits an edit proposal. The proposal is validated, stored,
    and pushed to the user's WebSocket session for approval. Nothing is
    written to disk at this stage.
    """
    svc = _get_proposal_service(request)
    tool_call = ToolCall(
        tool_name=body.tool_name,
        target_path=body.target_path,
        content=body.content,
        patch=body.patch,
        metadata=body.metadata,
    )
    try:
        proposal = await svc.create_proposal(tool_call, context)
    except SecurityError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except AuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))

    return {
        "proposal_id": proposal.proposal_id,
        "risk_level": proposal.risk_level,
        "requires_mfa": proposal.requires_mfa,
        "expires_at": proposal.expires_at.isoformat(),
        "diff_hash": proposal.diff_hash,
        "status": "PENDING_APPROVAL",
    }


@router.post("/{proposal_id}/approve")
async def approve_edit(
    proposal_id: str,
    body: ApproveRequest,
    request: Request,
    context: RequestContext = Depends(_get_context),
    _mfa=Depends(require_mfa),
):
    """User explicitly approves an edit proposal. MFA required."""
    if body.mfa_token:
        context = RequestContext(
            **{**context.__dict__, "mfa_verified": True}
        )
    svc = _get_proposal_service(request)
    try:
        result = await svc.execute_approved(proposal_id, body.session_token, context)
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ProposalExpiredError as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc))
    except SessionMismatchError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))
    except AuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except ValueError as exc:
        # Tamper detected (diff_hash mismatch)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))

    return {
        "status": "APPLIED",
        "proposal_id": result.proposal_id,
        "target_path": result.target_path,
        "bytes_written": result.bytes_written,
        "content_hash": result.content_hash,
        "snapshot_id": result.snapshot_id,
        "audit_entry_id": result.audit_entry_id,
    }


@router.post("/{proposal_id}/reject", status_code=status.HTTP_200_OK)
async def reject_edit(
    proposal_id: str,
    request: Request,
    context: RequestContext = Depends(_get_context),
):
    """User explicitly rejects an edit proposal. No file is modified."""
    svc = _get_proposal_service(request)
    try:
        await svc.handle_approval_response(proposal_id, "REJECTED", "", context)
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return {"status": "REJECTED", "proposal_id": proposal_id}


@router.post("/{proposal_id}/rollback")
async def rollback_edit(
    proposal_id: str,
    body: RollbackRequest,
    request: Request,
    context: RequestContext = Depends(_get_context),
    _mfa=Depends(require_mfa),
):
    """
    Roll back a previously approved write.
    Restores the file to its pre-write state from the snapshot.
    MFA required.
    """
    redis = request.app.state.redis
    snap_svc = SnapshotService(redis_client=redis)
    audit_svc = AuditService(redis_client=redis)

    try:
        snapshot_id = await snap_svc.get_by_proposal(proposal_id)
        meta = await snap_svc.restore(snapshot_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    # Build a minimal proposal stub for the audit log
    class _Stub:
        pass
    stub = _Stub()
    stub.proposal_id = proposal_id
    stub.user_id = context.user_id
    stub.session_id = context.session_id
    stub.tool_name = "rollback"
    stub.target_path = meta["restored_path"]
    stub.diff_hash = meta["restored_hash"]
    stub.agent_trace_id = context.trace_id
    stub.risk_level = "ROLLBACK"

    audit_id = await audit_svc.log(
        proposal=stub,
        action="ROLLED_BACK",
        snapshot_id=snapshot_id,
        context=context,
    )

    return {
        "status": "ROLLED_BACK",
        "proposal_id": proposal_id,
        "snapshot_id": snapshot_id,
        "restored_path": meta["restored_path"],
        "restored_hash": meta["restored_hash"],
        "audit_entry_id": audit_id,
    }


@router.get("/{proposal_id}/status")
async def proposal_status(
    proposal_id: str,
    request: Request,
    context: RequestContext = Depends(_get_context),
):
    """Get the full audit trail for a proposal."""
    redis = request.app.state.redis
    audit_svc = AuditService(redis_client=redis)
    history = await audit_svc.get_history(proposal_id)
    return {"proposal_id": proposal_id, "audit_trail": history}
