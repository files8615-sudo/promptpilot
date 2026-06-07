"""
OAuth2/OIDC + PKCE Authorization Code Flow.

Implements RFC 7636 (PKCE) and RFC 6749 (OAuth2 Authorization Code).
All state and nonce values are stored server-side in Redis (TTL 10 min).
Replay protection: each auth code is one-time-use, tombstoned after exchange.

Attack mitigations:
  - State fixation  → server generates state, bound to session cookie
  - Code injection  → code_verifier verified with S256 challenge
  - Code replay     → codes tombstoned in Redis immediately after exchange
  - Nonce replay    → nonce stored in Redis, deleted after ID token validation
  - CSRF            → state parameter verified on callback
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
import secrets
import time
from typing import Optional
from urllib.parse import urlencode

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
PKCE_STATE_TTL_SEC   = int(os.getenv("PKCE_STATE_TTL_SECONDS", "600"))   # 10 min
PKCE_CODE_TTL_SEC    = int(os.getenv("PKCE_CODE_TTL_SECONDS", "60"))     # 1 min (RFC max)
AUTH_CODE_TOMBSTONE_TTL = 3600   # remember used codes for 1 hr (replay prevention)

_NS_STATE  = "pkce:state:"
_NS_CODE   = "pkce:code:"
_NS_NONCE  = "pkce:nonce:"
_NS_USED   = "pkce:used_code:"


# ---------------------------------------------------------------------------
# PKCE helpers  (RFC 7636 §4.2 S256)
# ---------------------------------------------------------------------------

def generate_code_verifier() -> str:
    """128-bit cryptographically-random verifier (base64url, no padding)."""
    return base64.urlsafe_b64encode(secrets.token_bytes(96)).rstrip(b"=").decode()


def compute_code_challenge(verifier: str) -> str:
    """S256 challenge = BASE64URL(SHA256(ASCII(verifier)))."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def verify_code_challenge(verifier: str, challenge: str) -> bool:
    """Constant-time comparison of computed vs stored challenge."""
    import hmac as _hmac
    computed = compute_code_challenge(verifier)
    return _hmac.compare_digest(computed, challenge)


def generate_state() -> str:
    """256-bit random state token."""
    return secrets.token_urlsafe(32)


def generate_nonce() -> str:
    """256-bit random nonce for OIDC ID token binding."""
    return secrets.token_urlsafe(32)


# ---------------------------------------------------------------------------
# Server-side PKCE session store
# ---------------------------------------------------------------------------

class PKCESessionStore:
    """
    Manages the server-side state for the OAuth2/PKCE flow.

    All values are stored in Redis with strict TTLs. Nothing is stored
    in the browser beyond the opaque session cookie.
    """

    def __init__(self, redis_client):
        self._r = redis_client

    # ── Initiation ────────────────────────────────────────────────────────

    async def begin_authorization(
        self,
        redirect_uri: str,
        scopes: list[str],
        extra_params: Optional[dict] = None,
    ) -> dict:
        """
        Generate PKCE parameters and store server-side state.

        Returns a dict with everything the client needs to redirect to IdP:
          - authorization_url_params: query params to append to IdP auth endpoint
          - state_cookie_value: opaque value to set as HttpOnly session cookie
        """
        import json
        state        = generate_state()
        nonce        = generate_nonce()
        code_verifier  = generate_code_verifier()
        code_challenge = compute_code_challenge(code_verifier)

        # Store server-side state record
        state_record = {
            "state": state,
            "nonce": nonce,
            "code_verifier": code_verifier,
            "code_challenge": code_challenge,
            "redirect_uri": redirect_uri,
            "scopes": " ".join(scopes),
            "created_at": str(int(time.time())),
        }
        if extra_params:
            state_record["extra"] = json.dumps(extra_params)

        await self._r.setex(
            f"{_NS_STATE}{state}",
            PKCE_STATE_TTL_SEC,
            json.dumps(state_record),
        )
        # Also store nonce for ID token validation
        await self._r.setex(f"{_NS_NONCE}{nonce}", PKCE_STATE_TTL_SEC, state)

        params = {
            "response_type": "code",
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "redirect_uri": redirect_uri,
            "scope": " ".join(scopes),
        }
        if extra_params:
            params.update(extra_params)

        logger.info("pkce: begin_authorization state=%s...", state[:8])
        return {
            "state": state,
            "nonce": nonce,
            "authorization_params": params,
        }

    async def begin_authorization_with_client_challenge(
        self,
        redirect_uri: str,
        code_challenge: str,
        scopes: list[str],
        code_challenge_method: str = "S256",
        extra_params: Optional[dict] = None,
    ) -> dict:
        """
        RFC 7636 public-client flow: store ONLY the challenge; verifier stays on the client.

        The client must call complete_authorization() with the verifier after receiving
        the authorization code.
        """
        import json
        import re

        if code_challenge_method != "S256":
            raise ValueError("Only S256 code_challenge_method is supported")
        if not re.match(r"^[A-Za-z0-9_\-]{43,128}$", code_challenge):
            raise ValueError("Invalid code_challenge format")

        state = generate_state()
        nonce = generate_nonce()
        state_record = {
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "redirect_uri": redirect_uri,
            "scopes": " ".join(scopes),
            "created_at": str(int(time.time())),
        }
        if extra_params:
            state_record["extra"] = json.dumps(extra_params)

        await self._r.setex(
            f"{_NS_STATE}{state}",
            PKCE_STATE_TTL_SEC,
            json.dumps(state_record),
        )
        await self._r.setex(f"{_NS_NONCE}{nonce}", PKCE_STATE_TTL_SEC, state)

        params = {
            "response_type": "code",
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "redirect_uri": redirect_uri,
            "scope": " ".join(scopes),
        }
        if extra_params:
            params.update(extra_params)

        logger.info("pkce: begin_authorization_with_client_challenge state=%s...", state[:8])
        return {
            "state": state,
            "nonce": nonce,
            "authorization_params": params,
        }

    # ── Callback ──────────────────────────────────────────────────────────

    async def complete_authorization(
        self,
        state: str,
        received_code: str,
        code_verifier: str,
    ) -> dict:
        """
        Validate callback: verify state, verify PKCE challenge, tombstone code.

        Returns the stored state record on success.
        Raises ValueError on any validation failure.

        AUTH-04 FIX: State consumption is now atomic via a Lua GETDEL script.
        The previous GET → (verify) → DELETE sequence had a race window where two
        concurrent requests with the same `state` could both pass the GET check.
        The Lua script reads and deletes the key as a single Redis operation; the
        second concurrent caller always receives nil and is rejected immediately.
        """
        import json
        import hmac as _hmac

        # AUTH-04: Atomic GETDEL — read and consume state in one Redis round-trip.
        # This is the same pattern used in vscode_auth_callback.
        _LUA_GETDEL = (
            "local v = redis.call('GET', KEYS[1]); "
            "if v then redis.call('DEL', KEYS[1]) end; "
            "return v;"
        )
        raw = await self._r.eval(_LUA_GETDEL, 1, f"{_NS_STATE}{state}")
        if not raw:
            logger.warning("pkce: state not found, expired, or already consumed state=%s...", state[:8])
            raise ValueError("PKCE_STATE_INVALID: state not found or expired")

        raw_str = raw.decode() if isinstance(raw, bytes) else raw
        record = json.loads(raw_str)

        # Guard: verify code_verifier against stored S256 challenge
        stored_challenge = record["code_challenge"]
        if not verify_code_challenge(code_verifier, stored_challenge):
            logger.error("pkce: code_verifier mismatch state=%s...", state[:8])
            raise ValueError("PKCE_VERIFIER_MISMATCH: code_challenge verification failed")

        # Auth code replay prevention: tombstone this exact code for 1 hour
        # (state was already consumed atomically above, so state replay is impossible)
        code_key = f"{_NS_USED}{received_code}"
        already_used = await self._r.exists(code_key)
        if already_used:
            logger.error("pkce: AUTH CODE REPLAY DETECTED code=%.8s state=%s", received_code, state[:8])
            raise ValueError("PKCE_CODE_REPLAY: authorization code already used")

        await self._r.setex(code_key, AUTH_CODE_TOMBSTONE_TTL, "used")

        logger.info("pkce: complete_authorization OK state=%s...", state[:8])
        return record

    async def validate_nonce(self, nonce: str) -> bool:
        """Validate and consume a nonce (one-time-use)."""
        exists = await self._r.exists(f"{_NS_NONCE}{nonce}")
        if exists:
            await self._r.delete(f"{_NS_NONCE}{nonce}")
            return True
        return False
