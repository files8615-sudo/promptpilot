from __future__ import annotations

import os
import time
from typing import Optional, List, Dict, Any
import jwt
from jwt import PyJWTError as JWTError

DEFAULT_ALG = "HS256"


from config.settings import get_settings

def _signing_key() -> str:
    settings = get_settings()
    key = settings.capability_signing_key or settings.secret_key or ("dev-secret" if settings.is_development else "")
    if not key:
        raise ValueError("Capability signing key is required but missing.")
    return key


def issue_capability_token(tenant_id: str, subject: str, caps: List[str], expires_in: int = 300) -> str:
    now = int(time.time())
    payload = {
        "sub": subject,
        "tid": tenant_id,
        "caps": caps,
        "iss": "capability",
        "iat": now,
        "exp": now + int(expires_in),
    }
    return jwt.encode(payload, _signing_key(), algorithm=DEFAULT_ALG)


def verify_capability_token(token: str) -> Optional[Dict[str, Any]]:
    """Verify a locally-issued capability token (HS256). Returns payload on success."""
    try:
        payload = jwt.decode(token, _signing_key(), algorithms=[DEFAULT_ALG], options={"require_exp": True})
        # basic shape validation
        if not isinstance(payload.get("caps"), list):
            return None
        return payload
    except JWTError:
        return None
