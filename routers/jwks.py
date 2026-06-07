"""
JWKS endpoint — /.well-known/jwks.json

Serves the RSA public key in JWKS format so any token verifier
(extension, frontend, third-party) can validate RS256-signed tokens
without needing the private key or a shared secret.

RFC 7517 (JSON Web Key Set) compliant.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
from typing import Optional

from fastapi import APIRouter

logger = logging.getLogger(__name__)

router = APIRouter(tags=["OIDC Discovery"])


@router.get("/.well-known/jwks.json")
async def jwks_endpoint():
    """
    Public JWKS endpoint for RS256 public key distribution.
    Verifiers (extensions, frontends) call this to get the public key
    for validating access tokens. The private key never leaves the server.
    """
    jwks = _build_jwks()
    if not jwks:
        # Fallback: return empty keyset (symmetric HS256 keys are not published)
        return {"keys": []}
    return jwks


@router.get("/.well-known/openid-configuration")
async def oidc_discovery():
    """OIDC discovery document for IdP-compatible token endpoints."""
    base_url = os.getenv("BASE_URL", "https://api.example.com")
    return {
        "issuer": base_url,
        "authorization_endpoint": f"{base_url}/auth/oauth/authorize",
        "token_endpoint": f"{base_url}/auth/token",
        "jwks_uri": f"{base_url}/.well-known/jwks.json",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": ["RS256"],
        "scopes_supported": ["openid", "profile", "email"],
        "token_endpoint_auth_methods_supported": ["none"],  # PKCE public client
        "code_challenge_methods_supported": ["S256"],
    }


def _build_jwks() -> Optional[dict]:
    """Build JWKS dict from the configured RSA public key."""
    pub_pem = _get_rsa_public_key_pem()
    if not pub_pem:
        return None
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.backends import default_backend

        pub_key = serialization.load_pem_public_key(pub_pem.encode(), backend=default_backend())
        pub_numbers = pub_key.public_numbers()

        def _b64url(n: int) -> str:
            raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
            return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

        # Stable KID from SHA-256 of DER
        der = pub_key.public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        kid = hashlib.sha256(der).hexdigest()[:16]

        return {
            "keys": [{
                "kty": "RSA",
                "alg": "RS256",
                "use": "sig",
                "kid": kid,
                "n": _b64url(pub_numbers.n),
                "e": _b64url(pub_numbers.e),
            }]
        }
    except ImportError:
        logger.warning("jwks: cryptography package not installed, cannot serve JWKS")
        return None
    except Exception as exc:
        logger.error("jwks: failed to build JWKS: %s", exc)
        return None


def _get_rsa_public_key_pem() -> Optional[str]:
    key = os.getenv("RSA_PUBLIC_KEY", "")
    if key:
        return key.replace("\\n", "\n")
    key_file = os.getenv("RSA_PUBLIC_KEY_FILE", "")
    if key_file and os.path.isfile(key_file):
        try:
            with open(key_file) as f:
                return f.read()
        except Exception:
            pass
    # Check generated keys directory
    local_key = os.path.join(os.path.dirname(__file__), "..", "keys", "public_key.pem")
    if os.path.isfile(local_key):
        try:
            with open(local_key) as f:
                return f.read()
        except Exception:
            pass
    return None
