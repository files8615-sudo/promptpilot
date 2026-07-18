from __future__ import annotations

import os
import hmac
import hashlib
import time
from typing import Tuple
from fastapi import HTTPException, Request

from config.settings import get_settings

settings = get_settings()
_TOOL_KEY = settings.tool_signing_key or settings.secret_key or ("dev-tool-key" if settings.is_development else "")
if not _TOOL_KEY:
    raise ValueError("Tool signing key is required but missing.")
_TIMESTAMP_TOLERANCE = settings.tool_sig_tol_seconds


def _now_ts() -> int:
    return int(time.time())


def verify_tool_signature(headers: dict, body: bytes) -> Tuple[bool, str]:
    """Verify HMAC-SHA256 signed tool invocation.

    Expected headers:
      - X-Tool-Timestamp: unix seconds
      - X-Tool-Signature: hex HMAC over (timestamp + '.' + body)
    """
    ts = headers.get("x-tool-timestamp")
    sig = headers.get("x-tool-signature")
    if not ts or not sig:
        return False, "missing_headers"
    try:
        ts_i = int(ts)
    except Exception:
        return False, "invalid_timestamp"
    if abs(_now_ts() - ts_i) > _TIMESTAMP_TOLERANCE:
        return False, "stale_timestamp"

    mac = hmac.new(_TOOL_KEY.encode("utf-8"), digestmod=hashlib.sha256)
    mac.update(f"{ts}".encode("utf-8"))
    mac.update(b".")
    mac.update(body or b"")
    expected = mac.hexdigest()
    if not hmac.compare_digest(expected, sig):
        return False, "bad_signature"
    return True, "ok"


def require_tool_signature(request: Request, body_bytes: bytes) -> None:
    ok, reason = verify_tool_signature({k.lower(): v for k, v in request.headers.items()}, body_bytes)
    if not ok:
        raise HTTPException(status_code=401, detail=f"Invalid tool signature: {reason}")
