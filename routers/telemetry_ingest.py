"""
routers/telemetry_ingest.py
============================
FastAPI router for frontend / extension telemetry ingestion.

POST /api/telemetry/ingest  — batch event receiver (no auth required,
                              rate-limited by correlation_id)
GET  /api/telemetry/health  — liveness check for telemetry pipeline
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Request
from pydantic import BaseModel, Field

from observability.instruments import record_extension_event, record_extension_auth_failure
from observability.metrics import (
    http_requests_total, extension_events_total
)
from tracing.propagation import log_with_trace

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/telemetry", tags=["telemetry"])

# ── Models ───────────────────────────────────────────────────────────────────
class TelemetryEvent(BaseModel):
    type:       str
    ts:         Optional[str] = None
    session_id: Optional[str] = None
    org_id:     Optional[str] = ""
    user_id:    Optional[str] = ""
    sdk_ver:    Optional[str] = ""
    app_ver:    Optional[str] = ""
    # Flexible payload
    data:       Optional[Dict[str, Any]] = Field(default_factory=dict)
    # Allow extra top-level fields
    model_config = {"extra": "allow"}


class TelemetryBatch(BaseModel):
    events: List[TelemetryEvent]


# ── Handlers ─────────────────────────────────────────────────────────────────
@router.post("/ingest", status_code=202)
async def ingest_telemetry(
    batch: TelemetryBatch,
    request: Request,
    background_tasks: BackgroundTasks,
):
    """
    Accept a batch of frontend / extension telemetry events.
    Processes asynchronously — always returns 202 to the client.
    """
    correlation_id = getattr(request.state, "correlation_id", "unknown")
    background_tasks.add_task(_process_batch, batch.events, correlation_id)
    return {"accepted": len(batch.events), "correlation_id": correlation_id}


@router.get("/health")
async def telemetry_health():
    """Liveness check for the telemetry ingest pipeline."""
    return {"status": "ok", "ts": time.time()}


# ── Background processor ──────────────────────────────────────────────────────
def _process_batch(events: List[TelemetryEvent], correlation_id: str) -> None:
    """
    Route each telemetry event type to the appropriate metric/log handler.
    Runs in a background task — must not raise.
    """
    for event in events:
        try:
            _route_event(event)
        except Exception as exc:
            logger.debug(
                "telemetry_ingest: failed to process event type=%s: %s",
                event.type, exc
            )


def _route_event(event: TelemetryEvent) -> None:
    t = event.type
    org_id  = event.org_id  or ""
    user_id = event.user_id or ""
    ext_data = event.model_extra or {}

    if t == "js_error":
        logger.warning(
            "frontend_js_error",
            extra=log_with_trace(
                "js_error",
                message=ext_data.get("message", ""),
                filename=ext_data.get("filename", ""),
                lineno=ext_data.get("lineno", 0),
                session_id=event.session_id or "",
                org_id=org_id,
            )
        )

    elif t == "unhandled_rejection":
        logger.warning(
            "frontend_unhandled_rejection",
            extra={"reason": ext_data.get("reason", "")[:512], "org_id": org_id}
        )

    elif t == "web_vital":
        name  = ext_data.get("name", "")
        value = float(ext_data.get("value", 0))
        logger.info("web_vital name=%s value=%.1f org=%s", name, value, org_id)

    elif t == "api_request":
        status     = int(ext_data.get("status", 0))
        latency_ms = float(ext_data.get("latency_ms", 0))
        method     = ext_data.get("method", "GET")
        url        = ext_data.get("url", "")
        logger.debug("frontend_api_request method=%s url=%s status=%d lat=%.0fms",
                     method, url, status, latency_ms)

    elif t == "api_error":
        logger.warning("frontend_api_error url=%s error=%s",
                       ext_data.get("url", ""), ext_data.get("error", ""))

    elif t in ("ws_event", "websocket_event"):
        ev_name = ext_data.get("event", "unknown")
        logger.info("frontend_ws_event event=%s org=%s", ev_name, org_id)

    elif t == "extension_event":
        ext_type = ext_data.get("ext_type", "unknown")
        ev_name  = ext_data.get("event", "unknown")
        version  = ext_data.get("version", "")
        success  = bool(ext_data.get("success", True))
        latency  = float(ext_data.get("latency_ms", 0))
        record_extension_event(
            ext_type, ev_name,
            user_id=user_id, version=version,
            success=success, latency_ms=latency,
        )
        if "auth_fail" in ev_name or ev_name == "auth_failure":
            record_extension_auth_failure(
                ext_type,
                reason=ext_data.get("reason", "unknown"),
                user_id=user_id,
            )

    elif t == "long_task":
        duration = float(ext_data.get("duration", 0))
        if duration > 200:
            logger.warning("frontend_long_task duration=%.0fms org=%s", duration, org_id)

    elif t == "navigation":
        logger.debug("spa_navigation action=%s path=%s org=%s",
                     ext_data.get("action", ""), ext_data.get("path", ""), org_id)

    elif t == "custom":
        logger.info("custom_event name=%s org=%s props=%s",
                    ext_data.get("name", ""), org_id, str(ext_data)[:256])
