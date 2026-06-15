"""
csp_report_router.py
━━━━━━━━━━━━━━━━━━━━
FastAPI Router for parsing, rate-governing, and deduplicating real-time client-side Content-Security-Policy (CSP) violations.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import time
from typing import Optional, Dict, Set
from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Security"])

# Global memory registry to track active violation statistics for SRE visualization
CSP_VIOLATIONS_STATS = {
    "total_violations": 0,
    "duplicated_suppressed": 0,
    "abuse_alerts": 0,
    "last_violation": None
}

# Rate limit configuration: 50 reports/minute per client IP
RATE_LIMIT_TOKENS = 50.0
REFILL_RATE = 50.0 / 60.0  # refilled tokens per second
ip_buckets: Dict[str, dict] = {}

# Deduplication LRU/Set cache to prevent telemetry spam (max 1000 unique violation signatures)
DEDUPLICATION_CACHE: Set[str] = set()
MAX_DEDUPLICATION_ENTRIES = 1000


class CSPReportDetails(BaseModel):
    document_uri: str = Field(..., alias="document-uri")
    referrer: Optional[str] = ""
    blocked_uri: str = Field(..., alias="blocked-uri")
    violated_directive: str = Field(..., alias="violated-directive")
    original_policy: str = Field(..., alias="original-policy")
    source_file: Optional[str] = Field("", alias="source-file")
    line_number: Optional[int] = Field(None, alias="line-number")

    class Config:
        populate_by_name = True


class CSPReportPayload(BaseModel):
    csp_report: CSPReportDetails = Field(..., alias="csp-report")


def is_rate_limited(client_ip: str) -> bool:
    """Token bucket rate limiter checking if client exceeded 50 reports/minute."""
    now = time.time()
    if client_ip not in ip_buckets:
        ip_buckets[client_ip] = {"tokens": RATE_LIMIT_TOKENS, "last_update": now}
        return False

    bucket = ip_buckets[client_ip]
    elapsed = now - bucket["last_update"]
    refilled = elapsed * REFILL_RATE
    bucket["tokens"] = min(RATE_LIMIT_TOKENS, bucket["tokens"] + refilled)
    bucket["last_update"] = now

    if bucket["tokens"] >= 1.0:
        bucket["tokens"] -= 1.0
        return False
    return True


def is_duplicate(blocked_uri: str, violated_directive: str) -> bool:
    """Calculates hash of key fields and suppresses duplicate browser flood spam."""
    raw = f"{blocked_uri}:{violated_directive}"
    v_hash = hashlib.sha256(raw.encode()).hexdigest()
    
    if v_hash in DEDUPLICATION_CACHE:
        return True
        
    if len(DEDUPLICATION_CACHE) >= MAX_DEDUPLICATION_ENTRIES:
        # Prevent memory leaks by evicting an arbitrary entry
        try:
            DEDUPLICATION_CACHE.pop()
        except KeyError:
            pass
            
    DEDUPLICATION_CACHE.add(v_hash)
    return False


@router.post("/security/csp-report")
async def process_csp_report(request: Request, response: Response):
    """
    Receives and parses browser-generated CSP violation reports.
    Applies payload size caps, rate limiting, and duplication filters.
    Returns 204 No Content on success (set via response object).
    """
    from fastapi import HTTPException

    # Set success status to 204 No Content
    response.status_code = 204
    
    # 1. Size limiting (cap at 8KB to prevent memory exhaustion)
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > 8192:
        logger.warning("CSP Telemetry: Blocked oversized payload. Size: %s bytes", content_length)
        raise HTTPException(status_code=400, detail="Payload too large")

    body = await request.body()
    if len(body) > 8192:
        logger.warning("CSP Telemetry: Blocked oversized payload. Body size: %d bytes", len(body))
        raise HTTPException(status_code=400, detail="Payload too large")

    # 2. Token Bucket Rate Limiter
    client_ip = request.headers.get("x-forwarded-for") or (request.client.host if request.client else "unknown")
    if is_rate_limited(client_ip):
        CSP_VIOLATIONS_STATS["abuse_alerts"] += 1
        logger.warning("CSP Telemetry: Rate limit exceeded for client IP '%s'. Dropping report.", client_ip)
        raise HTTPException(status_code=429, detail="Too Many Requests")

    # 3. Payload Parsing & Schema Validation
    try:
        data = json.loads(body)
        payload = CSPReportPayload.model_validate(data)
    except Exception as exc:
        logger.warning("CSP Telemetry: Malformed payload parsed. Error: %s", exc)
        raise HTTPException(status_code=400, detail="Malformed JSON or schema validation error")

    report = payload.csp_report

    # 4. Violation Deduplication Cache
    if is_duplicate(report.blocked_uri, report.violated_directive):
        CSP_VIOLATIONS_STATS["duplicated_suppressed"] += 1
        # Suppress critical alert logging but return successfully
        return

    # Structure logging payload
    log_data = {
        "event_type": "CSP_VIOLATION",
        "document_uri": report.document_uri,
        "blocked_uri": report.blocked_uri,
        "violated_directive": report.violated_directive,
        "source_file": report.source_file,
        "line_number": report.line_number,
    }

    # Raise a high-priority on-call alert log
    logger.critical("SECURITY VIOLATION DETECTED: Content-Security-Policy breached! Blocked URI '%s' in %s (directive: %s)",
                    report.blocked_uri, report.document_uri, report.violated_directive)

    # Update active statistics
    CSP_VIOLATIONS_STATS["total_violations"] += 1
    CSP_VIOLATIONS_STATS["last_violation"] = log_data

    # 5. Side-channel Mitigation: Jitter (10ms - 50ms random timing delay)
    await asyncio.sleep(random.uniform(0.010, 0.050))


def get_csp_violations_stats():
    """Retrieve SRE cockpit telemetry stats for CSP violations."""
    return CSP_VIOLATIONS_STATS
