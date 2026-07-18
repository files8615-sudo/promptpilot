"""
services/tenant_crypto.py
─────────────────────────
Granular Envelope Encryption (GEE) module for Aegis OS.
Derives a master Key Encryption Key (KEK) and manages per-user Data Encryption Keys (DEKs)
to enable zero-trust at-rest protection and instantaneous cryptographic erasure (Crypto-Shredding).
"""
import os
import base64
import hashlib
import logging
from cryptography.fernet import Fernet
from sqlalchemy.ext.asyncio import AsyncSession
from database.models import User
from config.settings import get_settings

logger = logging.getLogger(__name__)

# Derive a cryptographically sound base64 URL-safe 32-byte KEK from raw master environment variable
_MASTER_KEY_RAW = get_settings().aegis_master_key
if not _MASTER_KEY_RAW or _MASTER_KEY_RAW == "default-aegis-sovereign-master-key-32-chars-long!":
    raise RuntimeError(
        "CRITICAL SECURITY CONFIGURATION ERROR: "
        "AEGIS_MASTER_KEY must be securely provided in the environment. "
        "The default fallback has been disabled to prevent PII exposure."
    )
_hashed = hashlib.sha256(_MASTER_KEY_RAW.encode()).digest()
_KEK = base64.urlsafe_b64encode(_hashed)
_kek_fernet = Fernet(_KEK)

def generate_dek() -> str:
    """Generate a random base64-encoded Fernet key to serve as a Data Encryption Key (DEK)."""
    return Fernet.generate_key().decode()

def encrypt_dek(dek: str) -> str:
    """Encrypt the raw Data Encryption Key (DEK) using the platform-wide KEK."""
    return _kek_fernet.encrypt(dek.encode()).decode()

def decrypt_dek(encrypted_dek: str) -> str:
    """Decrypt the user's Data Encryption Key (DEK) using the platform-wide KEK."""
    try:
        return _kek_fernet.decrypt(encrypted_dek.encode()).decode()
    except Exception as exc:
        logger.error("Failed to decrypt user DEK via KEK: %s", exc)
        raise RuntimeError("Master Key mismatch or DEK corruption. Access to PII denied.") from exc

def encrypt_payload(plaintext: str, dek_raw: str) -> str:
    """Encrypt a plaintext string payload using the user's decrypted DEK."""
    if not plaintext:
        return ""
    try:
        f = Fernet(dek_raw.encode())
        return f.encrypt(plaintext.encode()).decode()
    except Exception as exc:
        logger.error("Encryption of payload failed: %s", exc)
        raise

def decrypt_payload(ciphertext: str, dek_raw: str) -> str:
    """Decrypt a ciphertext payload using the user's decrypted DEK."""
    if not ciphertext:
        return ""
    if ciphertext.startswith("[REDACTED") or ciphertext.startswith("[ENCRYPTED"):
        return ciphertext
    if not ciphertext.startswith("gAAAAA"):
        return ciphertext
    try:
        f = Fernet(dek_raw.encode())
        return f.decrypt(ciphertext.encode()).decode()
    except Exception as exc:
        logger.warning("Decryption of payload failed (key may be shredded): %s", exc)
        return "[ENCRYPTED_PII_UNREADABLE_OR_KEY_SHREDDED]"

async def get_or_create_user_dek(user: User, db: AsyncSession) -> str:
    """
    Retrieve and decrypt the user's raw DEK. If the user doesn't have an encrypted DEK in 
    the database (backwards compatibility), dynamically generate and save one.
    """
    if not user.encrypted_dek:
        logger.info("User %s does not have an encrypted DEK. Provisioning new DEK dynamic trigger.", user.id)
        raw_key = generate_dek()
        enc_key = encrypt_dek(raw_key)
        user.encrypted_dek = enc_key
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return raw_key
    else:
        return decrypt_dek(user.encrypted_dek)
