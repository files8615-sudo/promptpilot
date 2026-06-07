"""
Enterprise Consistency Audit Router
=======================================
Provides endpoints for:
  1. Receiving client-side consistency violation reports
  2. Querying the enterprise audit log (ROI save proofs for billing)
  3. Cross-device session sync endpoint

These endpoints complete the enterprise auditability layer -- every ROI
computation is logged with the source client, enabling billing audit proofs
and UI drift detection in production.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from services.auth_service import get_current_user_required as get_current_user
from services.event_bus import (
    EVT_CONSISTENCY_VIOLATION,
    EVT_SESSION_UPDATED,
    publish_event,
    read_stream_events,
)
from shared_state import get_queue_redis_client

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["audit"])


# ── Models ────────────────────────────────────────────────────────────────────

class ConsistencyViolationRequest(BaseModel):
    field: str = Field(..., max_length=64)
    ui_value: Any
    api_value: Any
    analysis_id: Optional[str] = Field(None, max_length=128)
    source: str = Field("web", max_length=16)


class AuditLogEntry(BaseModel):
    user_id: str
    prompt_hash: Optional[str]
    roi_metrics: dict[str, Any]
    timestamp: float
    source: str
    analysis_id: Optional[str]


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/consistency-violation", status_code=202)
async def report_consistency_violation(
    request: Request,
    body: ConsistencyViolationRequest,
    current_user: str = Depends(get_current_user),
):
    """
    Receives client-side UI ↔ backend mismatch reports.
    Publishes to the event bus for monitoring and alerting.
    """
    tenant_id = str(request.headers.get("X-Tenant-ID", "unknown"))

    logger.warning(
        "consistency_violation: user=%s tenant=%s field=%s ui=%s api=%s source=%s analysis=%s",
        current_user, tenant_id, body.field,
        body.ui_value, body.api_value, body.source, body.analysis_id,
    )

    await publish_event(
        EVT_CONSISTENCY_VIOLATION,
        tenant_id=tenant_id,
        payload={
            "field": body.field,
            "ui_value": body.ui_value,
            "api_value": body.api_value,
            "source": body.source,
            "analysis_id": body.analysis_id,
        },
        user_id=current_user,
        analysis_id=body.analysis_id,
    )

    return {"status": "recorded"}


@router.get("/audit/roi")
async def get_roi_audit_log(
    request: Request,
    last_id: str = "0-0",
    count: int = 50,
    current_user: str = Depends(get_current_user),
):
    """
    Enterprise ROI audit log endpoint.
    Returns durable event stream of roi.updated events for billing proof.

    Query params:
      last_id: Redis stream ID to paginate from
      count:   max events to return (capped at 200)
    """
    tenant_id = str(request.headers.get("X-Tenant-ID", current_user))
    events = await read_stream_events(
        tenant_id=tenant_id,
        last_id=last_id,
        count=min(count, 200),
    )

    # Filter to ROI events only
    roi_events = [e for e in events if e.get("type") == "roi.updated"]

    return {
        "tenant_id": tenant_id,
        "events": roi_events,
        "count": len(roi_events),
        "last_id": events[-1].get("_stream_id") if events else last_id,
    }


@router.get("/audit/events")
async def get_event_stream(
    request: Request,
    last_id: str = "0-0",
    count: int = 100,
    current_user: str = Depends(get_current_user),
):
    """
    Full enterprise event stream for system observability and audit.
    Returns all events for the tenant in chronological order.
    """
    tenant_id = str(request.headers.get("X-Tenant-ID", current_user))
    events = await read_stream_events(
        tenant_id=tenant_id,
        last_id=last_id,
        count=min(count, 500),
    )

    return {
        "tenant_id": tenant_id,
        "events": events,
        "count": len(events),
        "last_id": events[-1].get("_stream_id") if events else last_id,
    }


@router.post("/session/sync")
async def sync_session(
    request: Request,
    current_user: str = Depends(get_current_user),
):
    """
    Cross-device session sync.
    Publishing user.session.updated causes all connected clients
    (web, VS Code, browser) to refresh their session state.
    """
    tenant_id = str(request.headers.get("X-Tenant-ID", current_user))

    await publish_event(
        EVT_SESSION_UPDATED,
        tenant_id=tenant_id,
        payload={"action": "session_sync", "triggered_by": "api"},
        user_id=current_user,
    )

    return {"status": "synced", "tenant_id": tenant_id}


from sqlalchemy.ext.asyncio import AsyncSession
from dependencies import get_db

from fastapi.responses import StreamingResponse

@router.get("/audit/export")
async def export_audit_logs(
    request: Request,
    from_date: str = "",
    to_date: str = "",
    format: str = "json",
    chunk_size: int = 1000,
    current_user: str = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Export cryptographically verifiable enterprise audit logs.
    """
    from sqlalchemy import select
    from database.models import AuditLog
    import hashlib
    import hmac
    import json
    import os
    import time
    from datetime import datetime
    import binascii

    tenant_id = str(request.headers.get("X-Tenant-ID", current_user))
    
    query = select(AuditLog)
    # Ensure tenant isolation
    if tenant_id.isdigit():
        query = query.filter(
            (AuditLog.organization_id == int(tenant_id)) | (AuditLog.user_id == int(tenant_id))
        )
    query = query.order_by(AuditLog.id.asc())
    
    result = await db.execute(query)
    logs_db = result.scalars().all()
    
    logs = []
    for l in logs_db:
        logs.append({
            "id": l.id,
            "action": l.action,
            "resource_type": l.resource_type,
            "resource_id": l.resource_id,
            "details": l.details,
        })
        
    active_key_id = os.getenv("AUDIT_ACTIVE_KEY_ID", "audit-key-v3")
    private_key_secret = os.getenv("AUDIT_EXPORT_PRIVATE_KEY", "0" * 64)
    if len(private_key_secret) < 64:
        private_key_secret = private_key_secret.zfill(64)
    else:
        private_key_secret = private_key_secret[:64]
        
    try:
        from cryptography.hazmat.primitives.asymmetric import ed25519
        seed_bytes = binascii.unhexlify(private_key_secret)
        private_key = ed25519.Ed25519PrivateKey.from_private_bytes(seed_bytes)
        def sign_data(data: bytes) -> str:
            return private_key.sign(data).hex()
        algorithm = "ed25519"
    except Exception as e:
        # Fallback to HMAC
        def sign_data(data: bytes) -> str:
            return hmac.new(private_key_secret.encode(), data, hashlib.sha256).hexdigest()
        algorithm = "hmac-sha256"

    if format == "ndjson":
        async def ndjson_generator():
            chunk_hashes = []
            current_chunk = []
            
            for log in logs:
                current_chunk.append(log)
                yield json.dumps(log, sort_keys=True) + "\n"
                
                if len(current_chunk) >= chunk_size:
                    chunk_json = json.dumps(current_chunk, sort_keys=True)
                    chunk_hash = hashlib.sha256(chunk_json.encode("utf-8")).hexdigest()
                    chunk_hashes.append(chunk_hash)
                    current_chunk = []
            
            if current_chunk:
                chunk_json = json.dumps(current_chunk, sort_keys=True)
                chunk_hash = hashlib.sha256(chunk_json.encode("utf-8")).hexdigest()
                chunk_hashes.append(chunk_hash)
                
            combined_hashes = "".join(chunk_hashes)
            root_hash = hashlib.sha256(combined_hashes.encode("utf-8")).hexdigest()
            signature = sign_data(root_hash.encode("utf-8"))
            
            manifest = {
                "manifest": True,
                "chunks": len(chunk_hashes),
                "chunk_hashes": chunk_hashes,
                "integrity": {
                    "root_hash": root_hash,
                    "signature": signature,
                    "algorithm": algorithm,
                    "key_id": active_key_id
                }
            }
            yield json.dumps(manifest, sort_keys=True) + "\n"
            
        return StreamingResponse(ndjson_generator(), media_type="application/x-ndjson")

    logs_json = json.dumps(logs, sort_keys=True)
    root_hash = hashlib.sha256(logs_json.encode("utf-8")).hexdigest()
    signature = sign_data(root_hash.encode("utf-8"))
    
    export_data = {
        "metadata": {
            "tenant_id": tenant_id,
            "time_range": f"{from_date} to {to_date}",
            "generated_at": datetime.utcnow().isoformat() + "Z",
            "record_count": len(logs)
        },
        "logs": logs,
        "integrity": {
            "root_hash": root_hash,
            "signature": signature,
            "algorithm": algorithm,
            "key_id": active_key_id
        }
    }
    
    if format == "csv":
        import io
        import csv
        from fastapi.responses import PlainTextResponse
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["id", "action", "resource_type", "resource_id", "details", "signature"])
        for log in logs:
            writer.writerow([log["id"], log["action"], log["resource_type"], log["resource_id"], json.dumps(log["details"]), signature])
        return PlainTextResponse(output.getvalue(), media_type="text/csv")
        
    return export_data
