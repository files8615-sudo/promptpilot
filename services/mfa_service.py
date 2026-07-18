"""
Multi-Factor Authentication (MFA) Service.

Implements TOTP (RFC 6238 / Google Authenticator-compatible) and
backup codes. Integrates with the Supabase MFA API when available,
with a local fallback for development.

Security guarantees:
  - TOTP window: ±30s (1 step tolerance — RFC 6238 §5.2 recommendation)
  - Backup codes: 10 × 16-char random codes, bcrypt-hashed at rest
  - Replay prevention: used TOTP codes tombstoned in Redis for 90s
  - Rate limiting: 5 failed attempts → 15-min lockout
  - Secrets encrypted at rest via Fernet (AES-128-CBC + HMAC)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import math
import os
import secrets
import struct
import time
from typing import Optional

import bcrypt

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
from config.settings import get_settings

MFA_ISSUER            = "PromptIntelligence"
MFA_TOTP_WINDOW       = 1   # ±steps
MFA_RATE_LIMIT_TRIES  = 5
MFA_LOCKOUT_SEC       = 900  # 15 min
MFA_SECRET_ENC_KEY    = get_settings().mfa_secret_enc_key

_NS_MFA_RATE   = "mfa:rate:"
_NS_MFA_USED   = "mfa:used:"
_NS_MFA_LOCKED = "mfa:lock:"
_NS_MFA_SECRET = "mfa:secret:"
_NS_MFA_BACKUP = "mfa:backup:"

BACKUP_CODE_COUNT  = 10
BACKUP_CODE_LENGTH = 16


# ---------------------------------------------------------------------------
# Encryption helpers (Fernet-compatible, no external dep required)
# ---------------------------------------------------------------------------

def _get_fernet():
    """Return Fernet instance for encrypting TOTP secrets at rest."""
    try:
        from cryptography.fernet import Fernet
        settings = get_settings()
        key = settings.mfa_secret_enc_key.encode() if settings.mfa_secret_enc_key else None
        if not key:
            sk = settings.secret_key
            if not sk or (settings.is_production and (sk == "dev-only-secret-key-not-for-prod" or "change-me" in sk)):
                raise ValueError("SECRET_KEY must be secure and set in production.")
            key = base64.urlsafe_b64encode(hashlib.sha256(sk.encode()).digest())
        return Fernet(key)
    except ImportError:
        return None


def _encrypt_secret(plain: str) -> str:
    """Encrypt TOTP secret with Fernet; fallback to base64 if cryptography not installed."""
    f = _get_fernet()
    if f:
        return f.encrypt(plain.encode()).decode()
    # Fallback: base64 (NOT secure — install cryptography package in production)
    logger.warning("mfa: cryptography not installed, TOTP secrets stored as base64 (INSECURE)")
    return base64.b64encode(plain.encode()).decode()


def _decrypt_secret(ciphertext: str) -> str:
    f = _get_fernet()
    if f:
        try:
            return f.decrypt(ciphertext.encode()).decode()
        except Exception:
            pass
    # Fallback: base64
    return base64.b64decode(ciphertext.encode()).decode()


# ---------------------------------------------------------------------------
# Pure-Python TOTP (RFC 6238)
# ---------------------------------------------------------------------------

def _hotp(secret_b32: str, counter: int) -> str:
    """HMAC-based OTP (RFC 4226)."""
    key = base64.b32decode(secret_b32.upper())
    msg = struct.pack(">Q", counter)
    h   = hmac.new(key, msg, hashlib.sha1).digest()
    offset = h[-1] & 0x0F
    code = struct.unpack(">I", h[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(code % 1_000_000).zfill(6)


def _totp(secret_b32: str, t: Optional[float] = None, step: int = 30) -> str:
    """Time-based OTP (RFC 6238)."""
    counter = int((t or time.time()) // step)
    return _hotp(secret_b32, counter)


def generate_totp_secret() -> str:
    """Generate a cryptographically random base32 TOTP secret (20 bytes = 160 bits)."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp_provisioning_uri(secret: str, account: str) -> str:
    """Return otpauth:// URI for QR code rendering."""
    from urllib.parse import quote
    return (
        f"otpauth://totp/{quote(MFA_ISSUER)}:{quote(account)}"
        f"?secret={secret}&issuer={quote(MFA_ISSUER)}&algorithm=SHA1&digits=6&period=30"
    )


def verify_totp_code(secret_b32: str, code: str, window: int = MFA_TOTP_WINDOW) -> bool:
    """Verify a 6-digit TOTP code within ±window steps (constant-time)."""
    code = code.replace(" ", "").strip()
    if not code.isdigit() or len(code) != 6:
        return False
    now    = time.time()
    step   = 30
    for delta in range(-window, window + 1):
        expected = _totp(secret_b32, now + (delta * step), step)
        if hmac.compare_digest(expected, code):
            return True
    return False


# ---------------------------------------------------------------------------
# MFA Service
# ---------------------------------------------------------------------------

class MFAService:
    """
    Provides TOTP enroll/verify and backup-code workflows.
    All persistent state lives in Redis with TTLs.
    """

    def __init__(self, redis_client):
        self._r = redis_client

    # ── Enrollment ────────────────────────────────────────────────────────

    async def enroll(self, user_id: str, email: str) -> dict:
        """
        Begin MFA enrollment.
        Returns the TOTP secret (base32) and provisioning URI.
        MUST call confirm_enrollment() with a valid code before MFA is active.
        """
        secret = generate_totp_secret()
        uri    = totp_provisioning_uri(secret, email)

        # Temporarily store encrypted secret (enrollment not yet confirmed)
        enc = _encrypt_secret(secret)
        await self._r.setex(
            f"{_NS_MFA_SECRET}{user_id}:pending",
            600,  # 10-minute enrollment window
            enc,
        )

        return {
            "secret": secret,          # Show once during enrollment
            "provisioning_uri": uri,
            "qr_data": uri,            # Client renders QR from this
            "backup_codes": None,      # Issued only after confirmation
        }

    async def confirm_enrollment(self, user_id: str, totp_code: str) -> dict:
        """
        Confirm enrollment by verifying first TOTP code.
        Promotes pending secret to active + issues backup codes.
        """
        # Load pending secret
        enc = await self._r.get(f"{_NS_MFA_SECRET}{user_id}:pending")
        if not enc:
            raise ValueError("MFA_ENROLLMENT_EXPIRED: no pending enrollment found")

        enc_str = enc.decode() if isinstance(enc, bytes) else enc
        secret  = _decrypt_secret(enc_str)

        if not verify_totp_code(secret, totp_code):
            raise ValueError("MFA_CODE_INVALID: TOTP code verification failed")

        # Promote to active
        await self._r.set(f"{_NS_MFA_SECRET}{user_id}", _encrypt_secret(secret))
        await self._r.delete(f"{_NS_MFA_SECRET}{user_id}:pending")

        # Issue backup codes
        backup_codes = await self._generate_backup_codes(user_id)

        logger.info("mfa: enrollment confirmed user=%s", user_id)
        return {
            "enrolled": True,
            "backup_codes": backup_codes,   # Show ONCE; user must store these
        }

    async def is_enrolled(self, user_id: str) -> bool:
        return bool(await self._r.exists(f"{_NS_MFA_SECRET}{user_id}"))

    # ── Verification ──────────────────────────────────────────────────────

    async def verify(self, user_id: str, code: str) -> bool:
        """
        Verify a TOTP code or backup code.
        Rate-limited: 5 failures → 15-min lockout.
        Replay-protected: used TOTP codes tombstoned for 90 seconds.
        """
        # Lockout check
        locked = await self._r.get(f"{_NS_MFA_LOCKED}{user_id}")
        if locked:
            remaining = await self._r.ttl(f"{_NS_MFA_LOCKED}{user_id}")
            raise PermissionError(f"MFA_LOCKED: too many failures, retry in {remaining}s")

        secret_enc = await self._r.get(f"{_NS_MFA_SECRET}{user_id}")
        if not secret_enc:
            raise ValueError("MFA_NOT_ENROLLED: user has no MFA registered")

        secret = _decrypt_secret(
            secret_enc.decode() if isinstance(secret_enc, bytes) else secret_enc
        )

        # Try backup code first (6-char codes are TOTP; 16-char are backup)
        code_clean = code.replace("-", "").replace(" ", "")
        if len(code_clean) == BACKUP_CODE_LENGTH:
            ok = await self._verify_backup_code(user_id, code_clean)
        else:
            ok = await self._verify_totp(user_id, secret, code_clean)

        if not ok:
            await self._record_failure(user_id)
            return False

        # Clear failure counter on success
        await self._r.delete(f"{_NS_MFA_RATE}{user_id}")
        return True

    async def _verify_totp(self, user_id: str, secret: str, code: str) -> bool:
        if not verify_totp_code(secret, code):
            return False
        # Replay prevention: tombstone this exact (timestamp, code) pair
        # AUTH-01 FIX: Use atomic SET NX EX to prevent concurrent race conditions
        step    = int(time.time()) // 30
        use_key = f"{_NS_MFA_USED}{user_id}:{step}:{code}"
        
        # set(nx=True) returns True if the key was set, None/False if it already existed
        is_new = await self._r.set(use_key, "used", ex=90, nx=True)
        if not is_new:
            logger.warning("mfa: TOTP replay detected user=%s code=%s", user_id, code)
            return False
            
        return True

    async def _verify_backup_code(self, user_id: str, code: str) -> bool:
        """Verify and consume one backup code (constant-time)."""
        import json
        raw = await self._r.get(f"{_NS_MFA_BACKUP}{user_id}")
        if not raw:
            return False
        hashes: list = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
        code_bytes = code.encode("utf-8")
        for i, stored_hash in enumerate(hashes):
            try:
                if bcrypt.checkpw(code_bytes, stored_hash.encode("utf-8")):
                    # Consume the code (remove from list)
                    hashes.pop(i)
                    await self._r.set(f"{_NS_MFA_BACKUP}{user_id}", json.dumps(hashes))
                    logger.info("mfa: backup code consumed user=%s remaining=%d", user_id, len(hashes))
                    return True
            except Exception:
                continue
        return False

    async def _generate_backup_codes(self, user_id: str) -> list[str]:
        """Generate, bcrypt-hash, and store 10 backup codes."""
        import json
        codes        = [secrets.token_hex(BACKUP_CODE_LENGTH // 2) for _ in range(BACKUP_CODE_COUNT)]
        hashed_codes = [bcrypt.hashpw(c.encode(), bcrypt.gensalt()).decode() for c in codes]
        await self._r.set(f"{_NS_MFA_BACKUP}{user_id}", json.dumps(hashed_codes))
        return codes  # Returned ONCE for user to record

    async def _record_failure(self, user_id: str) -> None:
        count = await self._r.incr(f"{_NS_MFA_RATE}{user_id}")
        await self._r.expire(f"{_NS_MFA_RATE}{user_id}", MFA_LOCKOUT_SEC)
        if count >= MFA_RATE_LIMIT_TRIES:
            await self._r.setex(f"{_NS_MFA_LOCKED}{user_id}", MFA_LOCKOUT_SEC, "1")
            logger.warning("mfa: LOCKOUT triggered user=%s after %d failures", user_id, count)

    async def revoke(self, user_id: str) -> None:
        """Remove all MFA state for a user (admin reset / re-enrollment)."""
        await self._r.delete(
            f"{_NS_MFA_SECRET}{user_id}",
            f"{_NS_MFA_SECRET}{user_id}:pending",
            f"{_NS_MFA_BACKUP}{user_id}",
            f"{_NS_MFA_RATE}{user_id}",
            f"{_NS_MFA_LOCKED}{user_id}",
        )
        logger.info("mfa: revoked all MFA state user=%s", user_id)


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
_mfa_service: Optional[MFAService] = None


def get_mfa_service() -> MFAService:
    global _mfa_service
    if _mfa_service is None:
        from services.redis_client_wrapper import get_redis_wrapper
        w = get_redis_wrapper()
        r = w.get_raw_client()
        if r is None:
            raise RuntimeError("MFAService: Redis unavailable (fail-closed)")
        _mfa_service = MFAService(r)
    return _mfa_service
