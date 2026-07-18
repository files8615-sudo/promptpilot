from __future__ import annotations

import os
import hmac
import hashlib
import json
import time
from typing import Dict, Any
from services.redis_client_wrapper import get_redis_wrapper

from config.settings import get_settings

settings = get_settings()
_HMAC_KEY = settings.attestation_hmac_secret or settings.audit_log_hmac_secret or settings.secret_key or ("dev-attest" if settings.is_development else "")
if not _HMAC_KEY:
    raise ValueError("Integrity Attestation key is required but missing.")


def _sign(data: bytes) -> str:
    mac = hmac.new(_HMAC_KEY.encode("utf-8"), digestmod=hashlib.sha256)
    mac.update(data)
    return mac.hexdigest()


async def record_attestation(execution_id: str, metadata: Dict[str, Any]) -> None:
    payload = {
        "execution_id": execution_id,
        "metadata": metadata,
        "ts": int(time.time()),
    }
    raw = json.dumps(payload, sort_keys=True).encode("utf-8")
    signature = _sign(raw)
    envelope = {"payload": payload, "sig": signature}

    # attempt Redis store; fall back to filesystem audit log
    try:
        redis = get_redis_wrapper()
        key = f"attestation:{execution_id}"
        await redis.setex(key, 7 * 24 * 3600, json.dumps(envelope))
    except Exception:
        # best-effort file log
        path = os.getenv("ATTESTATION_FALLBACK_PATH") or ".attestations.log"
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(envelope) + "\n")
