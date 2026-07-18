"""
auth/service_auth.py  —  P2-1: Service-to-Service HMAC Request Signing
=======================================================================

Internal requests between gateway, routing engine, billing workers, and
orchestration coordinator are authenticated via short-lived JWTs + HMAC body
signatures.  No inbound request from an internal caller should be trusted
without a valid signature.

Usage (caller):
    from auth.service_auth import sign_internal_request
    headers = sign_internal_request(body_bytes, service_id="billing-worker")
    response = httpx.post(url, content=body_bytes, headers=headers)

Usage (receiver / FastAPI dependency):
    from auth.service_auth import require_internal_service
    @router.post("/internal/process")
    async def process(request: Request, _: None = Depends(require_internal_service)):
        ...
"""
from __future__ import annotations

import hashlib
import hmac
import logging
from config.settings import get_settings
import os
import time
from typing import Optional

from fastapi import Depends, HTTPException, Request, status

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

_SHARED_SECRET = get_settings().internal_service_hmac_secret
_MAX_CLOCK_SKEW_S = 30          # reject timestamps older/newer than 30 s
_SERVICE_ID_HEADER = "X-Service-Id"
_TIMESTAMP_HEADER  = "X-Request-Timestamp"
_SIGNATURE_HEADER  = "X-Request-Signature"


def _derive_secret(service_id: str) -> bytes:
    """Derive a per-service key from the shared secret using HKDF."""
    if not _SHARED_SECRET:
        raise RuntimeError(
            "INTERNAL_SERVICE_HMAC_SECRET is not set. "
            "Set this env var before enabling service-to-service auth."
        )
    
    # HKDF extraction
    salt = b"\x00" * hashlib.sha256().digest_size
    ikm = _SHARED_SECRET.encode()
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    
    # HKDF expansion
    info = service_id.encode()
    okm = hmac.new(prk, info + bytes([1]), hashlib.sha256).digest()
    return okm


# ---------------------------------------------------------------------------
# Signing  (caller side)
# ---------------------------------------------------------------------------

def sign_internal_request(body: bytes, service_id: str) -> dict[str, str]:
    """Return a dict of headers that authenticate an internal service call.

    Args:
        body:       Raw request body bytes (use b"" for GET/DELETE).
        service_id: Logical name of the calling service, e.g. "billing-worker".

    Returns:
        Dict of headers to merge into the outbound request.

    Example::
        headers = sign_internal_request(b'{"foo": 1}', service_id="billing-worker")
        response = httpx.post(url, content=b'{"foo": 1}', headers=headers)
    """
    ts = str(int(time.time()))
    key = _derive_secret(service_id)
    message = f"{service_id}:{ts}:".encode() + body
    sig = hmac.new(key, message, hashlib.sha256).hexdigest()
    return {
        _SERVICE_ID_HEADER: service_id,
        _TIMESTAMP_HEADER:  ts,
        _SIGNATURE_HEADER:  sig,
    }


# ---------------------------------------------------------------------------
# Verification  (receiver side)
# ---------------------------------------------------------------------------

def verify_internal_request(
    service_id: str,
    timestamp_str: str,
    signature: str,
    body: bytes,
) -> bool:
    """Validate HMAC + timestamp window for an inbound internal request.

    Returns True only when:
      - service_id is non-empty
      - timestamp is within ±MAX_CLOCK_SKEW_S of now
      - HMAC-SHA256 matches

    Always returns False (never raises) so callers can branch cleanly.
    """
    try:
        if not service_id or not timestamp_str or not signature:
            return False

        ts = int(timestamp_str)
        now = int(time.time())
        if abs(now - ts) > _MAX_CLOCK_SKEW_S:
            logger.warning(
                "service_auth.clock_skew service_id=%s skew=%ds",
                service_id, now - ts,
            )
            return False

        key = _derive_secret(service_id)
        message = f"{service_id}:{timestamp_str}:".encode() + body
        expected = hmac.new(key, message, hashlib.sha256).hexdigest()
        valid = hmac.compare_digest(expected, signature)
        if not valid:
            logger.warning("service_auth.invalid_signature service_id=%s", service_id)
        return valid
    except Exception as exc:
        logger.error("service_auth.verify error: %s", exc)
        return False


# ---------------------------------------------------------------------------
# FastAPI dependency
# ---------------------------------------------------------------------------

async def require_internal_service(request: Request) -> str:
    """FastAPI dependency that enforces valid service HMAC on a route.

    Returns the verified service_id on success; raises 401/403 on failure.

    Usage::
        @router.post("/internal/flush-cache")
        async def flush(service_id: str = Depends(require_internal_service)):
            ...
    """
    service_id   = request.headers.get(_SERVICE_ID_HEADER, "")
    timestamp    = request.headers.get(_TIMESTAMP_HEADER, "")
    signature    = request.headers.get(_SIGNATURE_HEADER, "")

    if not (service_id and timestamp and signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing internal service authentication headers",
        )

    body = await request.body()
    if not verify_internal_request(service_id, timestamp, signature, body):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid internal service signature",
        )

    logger.info("service_auth.verified service_id=%s", service_id)
    return service_id


# ---------------------------------------------------------------------------
# Optional: allowlist enforcement
# ---------------------------------------------------------------------------

_ALLOWED_SERVICES: set[str] = {
    s.strip()
    for s in os.getenv("ALLOWED_INTERNAL_SERVICES", "billing-worker,routing-engine,audit-worker,coordinator").split(",")
    if s.strip()
}


async def require_allowlisted_service(
    service_id: str = Depends(require_internal_service),
) -> str:
    """Stricter variant — also validates service_id against an explicit allowlist."""
    if service_id not in _ALLOWED_SERVICES:
        logger.warning("service_auth.not_allowlisted service_id=%s", service_id)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Service '{service_id}' is not in the internal allowlist",
        )
    return service_id
