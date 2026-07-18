"""
Envelope Encryption Service for Prompt Data Protection

Implements AES-256-GCM envelope encryption with per-tenant DEKs (Data Encryption Keys)
and KEKs (Key Encryption Keys) managed by Vault/KMS.

Architecture:
  - Plaintext → DEK (AES-256-GCM) → Encrypted Data
  - DEK → KEK (Vault/KMS) → Encrypted DEK
  - Store: {version, encrypted_data, encrypted_dek, nonce, tag}

Security Properties:
  - Forward secrecy via key rotation
  - Per-tenant key isolation
  - KMS-backed key hierarchy
  - Versioned encryption schemes
  - Cryptographic binding (AAD)
"""
from __future__ import annotations

import base64
import json
import logging
import os
import secrets
from dataclasses import dataclass
from typing import Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

logger = logging.getLogger(__name__)

# Encryption version for backward compatibility
ENCRYPTION_VERSION = "v2"  # v1=Fernet(deprecated), v2=AES-GCM

# DEK size (256 bits = 32 bytes)
DEK_SIZE_BYTES = 32

# Nonce size for AES-GCM (96 bits = 12 bytes, NIST recommended)
NONCE_SIZE_BYTES = 12


@dataclass
class EncryptedPayload:
    """Encrypted data envelope with all necessary decryption metadata."""
    version: str
    encrypted_data: str  # base64
    encrypted_dek: str   # base64
    nonce: str           # base64
    tag: str             # base64 (embedded in encrypted_data for AESGCM)
    aad: Optional[str] = None  # Additional Authenticated Data (base64)

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "encrypted_data": self.encrypted_data,
            "encrypted_dek": self.encrypted_dek,
            "nonce": self.nonce,
            "tag": self.tag,
            "aad": self.aad,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "EncryptedPayload":
        return cls(
            version=d["version"],
            encrypted_data=d["encrypted_data"],
            encrypted_dek=d["encrypted_dek"],
            nonce=d["nonce"],
            tag=d.get("tag", ""),
            aad=d.get("aad"),
        )


class EnvelopeEncryptionService:
    """Production-grade envelope encryption using AES-256-GCM + Vault/KMS KEKs."""

    def __init__(self, kms_backend: "KMSBackend"):
        self._kms = kms_backend

    def encrypt(
        self,
        plaintext: str,
        tenant_id: str,
        aad: Optional[str] = None,
    ) -> EncryptedPayload:
        """
        Encrypt plaintext using envelope encryption.

        Args:
            plaintext: Data to encrypt
            tenant_id: Tenant identifier for DEK isolation
            aad: Additional Authenticated Data (not encrypted, but integrity-protected)

        Returns:
            EncryptedPayload with all decryption metadata
        """
        if not plaintext:
            raise ValueError("Cannot encrypt empty plaintext")

        # Generate ephemeral DEK (256-bit)
        dek = secrets.token_bytes(DEK_SIZE_BYTES)

        # Encrypt plaintext with DEK using AES-256-GCM
        aesgcm = AESGCM(dek)
        nonce = secrets.token_bytes(NONCE_SIZE_BYTES)

        # Prepare AAD (binds encryption to context)
        aad_bytes = aad.encode("utf-8") if aad else b""

        # Encrypt (returns ciphertext + tag appended)
        ciphertext = aesgcm.encrypt(
            nonce,
            plaintext.encode("utf-8"),
            aad_bytes,
        )

        # Encrypt DEK with tenant's KEK via KMS
        encrypted_dek = self._kms.encrypt_dek(dek, tenant_id)

        # Extract tag (last 16 bytes of ciphertext)
        tag = ciphertext[-16:]
        encrypted_data = ciphertext[:-16]

        return EncryptedPayload(
            version=ENCRYPTION_VERSION,
            encrypted_data=base64.b64encode(encrypted_data).decode("ascii"),
            encrypted_dek=base64.b64encode(encrypted_dek).decode("ascii"),
            nonce=base64.b64encode(nonce).decode("ascii"),
            tag=base64.b64encode(tag).decode("ascii"),
            aad=base64.b64encode(aad_bytes).decode("ascii") if aad_bytes else None,
        )

    def decrypt(self, payload: EncryptedPayload, tenant_id: str) -> str:
        """
        Decrypt envelope-encrypted payload.

        Args:
            payload: EncryptedPayload from encrypt()
            tenant_id: Tenant identifier for KEK lookup

        Returns:
            Decrypted plaintext

        Raises:
            ValueError: Invalid payload or authentication failure
        """
        if payload.version != ENCRYPTION_VERSION:
            raise ValueError(
                f"Unsupported encryption version: {payload.version}. "
                f"Current version: {ENCRYPTION_VERSION}"
            )

        # Decrypt DEK using tenant's KEK
        encrypted_dek = base64.b64decode(payload.encrypted_dek)
        dek = self._kms.decrypt_dek(encrypted_dek, tenant_id)

        # Decrypt data using DEK
        aesgcm = AESGCM(dek)
        nonce = base64.b64decode(payload.nonce)
        encrypted_data = base64.b64decode(payload.encrypted_data)
        tag = base64.b64decode(payload.tag)

        # Reconstruct full ciphertext (data + tag)
        ciphertext = encrypted_data + tag

        # Prepare AAD
        aad_bytes = base64.b64decode(payload.aad) if payload.aad else b""

        try:
            plaintext_bytes = aesgcm.decrypt(nonce, ciphertext, aad_bytes)
            return plaintext_bytes.decode("utf-8")
        except Exception as exc:
            logger.error(
                "Decryption failed for tenant=%s: %s",
                tenant_id[:8] if tenant_id else "none",
                type(exc).__name__,
            )
            raise ValueError("Decryption failed: authentication error") from exc

    def encrypt_batch(
        self,
        plaintexts: list[tuple[str, str]],  # (field_name, value)
        tenant_id: str,
        aad: Optional[str] = None,
    ) -> dict[str, EncryptedPayload]:
        """Encrypt multiple fields with the same DEK (efficiency optimization)."""
        if not plaintexts:
            return {}

        # Generate single DEK for all fields
        dek = secrets.token_bytes(DEK_SIZE_BYTES)
        encrypted_dek = self._kms.encrypt_dek(dek, tenant_id)

        results = {}
        for field_name, plaintext in plaintexts:
            if not plaintext:
                continue

            aesgcm = AESGCM(dek)
            nonce = secrets.token_bytes(NONCE_SIZE_BYTES)
            aad_bytes = aad.encode("utf-8") if aad else b""

            ciphertext = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), aad_bytes)
            tag = ciphertext[-16:]
            encrypted_data = ciphertext[:-16]

            results[field_name] = EncryptedPayload(
                version=ENCRYPTION_VERSION,
                encrypted_data=base64.b64encode(encrypted_data).decode("ascii"),
                encrypted_dek=base64.b64encode(encrypted_dek).decode("ascii"),
                nonce=base64.b64encode(nonce).decode("ascii"),
                tag=base64.b64encode(tag).decode("ascii"),
                aad=base64.b64encode(aad_bytes).decode("ascii") if aad_bytes else None,
            )

        return results


class KMSBackend:
    """Abstract KMS backend for DEK encryption/decryption."""

    def encrypt_dek(self, dek: bytes, tenant_id: str) -> bytes:
        """Encrypt DEK with tenant's KEK. Returns encrypted DEK bytes."""
        raise NotImplementedError

    def decrypt_dek(self, encrypted_dek: bytes, tenant_id: str) -> bytes:
        """Decrypt DEK using tenant's KEK. Returns plaintext DEK bytes."""
        raise NotImplementedError

    def rotate_kek(self, tenant_id: str) -> str:
        """Rotate tenant's KEK. Returns new KEK version/ID."""
        raise NotImplementedError


class VaultKMSBackend(KMSBackend):
    """HashiCorp Vault Transit backend for KEK operations."""

    def __init__(self, vault_client, transit_mount: str = "transit"):
        self._vault = vault_client
        self._mount = transit_mount

    def encrypt_dek(self, dek: bytes, tenant_id: str) -> bytes:
        """Encrypt DEK using Vault Transit."""
        key_name = self._key_name_for_tenant(tenant_id)

        # Ensure key exists
        self._ensure_key_exists(key_name)

        # Encrypt via Vault Transit
        dek_b64 = base64.b64encode(dek).decode("ascii")
        response = self._vault.secrets.transit.encrypt_data(
            name=key_name,
            plaintext=dek_b64,
            mount_point=self._mount,
        )

        # Returns: "vault:v1:..." ciphertext
        return response["data"]["ciphertext"].encode("utf-8")

    def decrypt_dek(self, encrypted_dek: bytes, tenant_id: str) -> bytes:
        """Decrypt DEK using Vault Transit."""
        key_name = self._key_name_for_tenant(tenant_id)
        ciphertext = encrypted_dek.decode("utf-8")

        response = self._vault.secrets.transit.decrypt_data(
            name=key_name,
            ciphertext=ciphertext,
            mount_point=self._mount,
        )

        dek_b64 = response["data"]["plaintext"]
        return base64.b64decode(dek_b64)

    def rotate_kek(self, tenant_id: str) -> str:
        """Rotate Vault Transit key."""
        key_name = self._key_name_for_tenant(tenant_id)

        self._vault.secrets.transit.rotate_key(
            name=key_name,
            mount_point=self._mount,
        )

        # Fetch new version
        response = self._vault.secrets.transit.read_key(
            name=key_name,
            mount_point=self._mount,
        )
        return str(response["data"]["latest_version"])

    def _key_name_for_tenant(self, tenant_id: str) -> str:
        """Generate Vault key name from tenant_id."""
        import hashlib
        # Hash tenant_id to avoid path traversal issues
        h = hashlib.sha256(tenant_id.encode()).hexdigest()[:16]
        return f"tenant-dek-{h}"

    def _ensure_key_exists(self, key_name: str) -> None:
        """Create Vault Transit key if it doesn't exist."""
        try:
            self._vault.secrets.transit.read_key(
                name=key_name,
                mount_point=self._mount,
            )
        except Exception:
            # Key doesn't exist - create it
            self._vault.secrets.transit.create_key(
                name=key_name,
                convergent_encryption=False,  # Different ciphertext each time
                derived=False,
                exportable=False,  # Never allow key export
                allow_plaintext_backup=False,
                key_type="aes256-gcm96",
                mount_point=self._mount,
            )
            logger.info("Created Vault Transit key: %s", key_name)


class LocalKMSBackend(KMSBackend):
    """
    Local KEK backend using environment variable master key.
    
    WARNING: For development/testing only. Production MUST use Vault/AWS KMS/GCP KMS.
    """

    def __init__(self):
        master_key_b64 = os.getenv("ENVELOPE_MASTER_KEY")
        if not master_key_b64:
            raise ValueError(
                "ENVELOPE_MASTER_KEY not set. "
                "Generate with: python -c 'import secrets; print(secrets.token_urlsafe(32))'"
            )
        self._master_key = base64.urlsafe_b64decode(master_key_b64)
        if len(self._master_key) != 32:
            raise ValueError("ENVELOPE_MASTER_KEY must be 32 bytes (256 bits)")

    def encrypt_dek(self, dek: bytes, tenant_id: str) -> bytes:
        """Encrypt DEK with master key + tenant-derived subkey."""
        subkey = self._derive_tenant_subkey(tenant_id)
        aesgcm = AESGCM(subkey)
        nonce = secrets.token_bytes(NONCE_SIZE_BYTES)
        ciphertext = aesgcm.encrypt(nonce, dek, None)
        # Return: nonce + ciphertext
        return nonce + ciphertext

    def decrypt_dek(self, encrypted_dek: bytes, tenant_id: str) -> bytes:
        """Decrypt DEK with master key + tenant-derived subkey."""
        if len(encrypted_dek) < NONCE_SIZE_BYTES:
            raise ValueError("Invalid encrypted DEK: too short")

        nonce = encrypted_dek[:NONCE_SIZE_BYTES]
        ciphertext = encrypted_dek[NONCE_SIZE_BYTES:]

        subkey = self._derive_tenant_subkey(tenant_id)
        aesgcm = AESGCM(subkey)
        return aesgcm.decrypt(nonce, ciphertext, None)

    def rotate_kek(self, tenant_id: str) -> str:
        """Local backend does not support KEK rotation (requires re-encryption)."""
        raise NotImplementedError(
            "KEK rotation requires Vault/KMS backend. "
            "Local backend does not support rotation."
        )

    def _derive_tenant_subkey(self, tenant_id: str) -> bytes:
        """Derive per-tenant subkey using HKDF."""
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        from cryptography.hazmat.primitives import hashes

        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=None,
            info=f"tenant-dek:{tenant_id}".encode("utf-8"),
        )
        return hkdf.derive(self._master_key)


# Singleton factory
_encryption_service: Optional[EnvelopeEncryptionService] = None


def get_encryption_service() -> EnvelopeEncryptionService:
    """Get or create singleton encryption service."""
    global _encryption_service
    if _encryption_service is None:
        # Try Vault first (production)
        try:
            from config.settings import get_settings
            settings = get_settings()
            if settings.vault_addr:
                import hvac
                vault_client = hvac.Client(url=settings.vault_addr)
                # Authenticate via K8s service account or VAULT_TOKEN
                if os.path.exists("/var/run/secrets/kubernetes.io/serviceaccount/token"):
                    with open("/var/run/secrets/kubernetes.io/serviceaccount/token") as f:
                        jwt = f.read().strip()
                    vault_client.auth.kubernetes.login(
                        role=settings.vault_role,
                        jwt=jwt,
                    )
                elif settings.vault_token:
                    vault_client.token = settings.vault_token

                if vault_client.is_authenticated():
                    kms_backend = VaultKMSBackend(vault_client)
                    logger.info("EnvelopeEncryptionService: using Vault KMS backend")
                else:
                    raise RuntimeError("Vault authentication failed")
            else:
                raise ValueError("VAULT_ADDR not set")
        except Exception as exc:
            logger.warning(
                "Vault KMS unavailable (%s), falling back to local KMS (dev only)",
                type(exc).__name__,
            )
            kms_backend = LocalKMSBackend()

        _encryption_service = EnvelopeEncryptionService(kms_backend)

    return _encryption_service
