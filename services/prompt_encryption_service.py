"""
Prompt Encryption Service Integration

Bridges EnvelopeEncryptionService with PromptAnalysis database model.
Handles:
- Transparent encryption on write
- Lazy decryption on read
- Backward compatibility with plaintext prompts
- Never logs decrypted content
"""
from __future__ import annotations

import json
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class PromptEncryptionService:
    """Integrates envelope encryption with prompt storage."""

    def __init__(self):
        from services.encryption.envelope_encryption import get_encryption_service
        self._encryption = get_encryption_service()

    def encrypt_prompt_fields(
        self,
        raw_prompt: Optional[str],
        best_prompt: Optional[str],
        tenant_id: str,
    ) -> dict:
        """
        Encrypt prompt fields for storage.

        Returns:
            dict with encrypted_raw_prompt, encrypted_best_prompt (JSON-serializable)
        """
        result = {}

        if raw_prompt:
            payload = self._encryption.encrypt(
                plaintext=raw_prompt,
                tenant_id=tenant_id,
                aad=f"prompt:raw:{tenant_id}",
            )
            result["encrypted_raw_prompt"] = payload.to_dict()

        if best_prompt:
            payload = self._encryption.encrypt(
                plaintext=best_prompt,
                tenant_id=tenant_id,
                aad=f"prompt:best:{tenant_id}",
            )
            result["encrypted_best_prompt"] = payload.to_dict()

        return result

    def decrypt_prompt_field(
        self,
        encrypted_payload: Optional[dict],
        tenant_id: str,
    ) -> Optional[str]:
        """
        Decrypt a single prompt field.

        Args:
            encrypted_payload: JSON dict from database
            tenant_id: Tenant identifier

        Returns:
            Decrypted plaintext or None
        """
        if not encrypted_payload:
            return None

        try:
            from services.encryption.envelope_encryption import EncryptedPayload

            payload = EncryptedPayload.from_dict(encrypted_payload)
            return self._encryption.decrypt(payload, tenant_id)
        except Exception as exc:
            logger.error(
                "Prompt decryption failed for tenant=%s: %s",
                tenant_id[:8] if tenant_id else "none",
                type(exc).__name__,
            )
            return None

    def get_prompt_with_fallback(
        self,
        analysis,
        field_name: str,
        tenant_id: str,
    ) -> Optional[str]:
        """
        Get prompt field with backward compatibility.

        Tries:
        1. Encrypted field (if present)
        2. Plaintext field (legacy)

        Args:
            analysis: PromptAnalysis model instance
            field_name: "raw_prompt" or "best_prompt"
            tenant_id: Tenant identifier

        Returns:
            Decrypted or plaintext prompt
        """
        encrypted_field = f"encrypted_{field_name}"

        # Try encrypted field first
        encrypted_value = getattr(analysis, encrypted_field, None)
        if encrypted_value:
            decrypted = self.decrypt_prompt_field(encrypted_value, tenant_id)
            if decrypted:
                logger.debug(
                    "Loaded encrypted %s for analysis_id=%s",
                    field_name, analysis.id
                )
                return decrypted
            else:
                logger.warning(
                    "Decryption failed for %s analysis_id=%s, falling back to plaintext",
                    field_name, analysis.id
                )

        # Fallback to plaintext (backward compatibility)
        plaintext_value = getattr(analysis, field_name, None)
        if plaintext_value:
            logger.debug(
                "Loaded plaintext %s for analysis_id=%s (legacy)",
                field_name, analysis.id
            )
            return plaintext_value

        return None


# Singleton
_prompt_encryption_service: Optional[PromptEncryptionService] = None


def get_prompt_encryption_service() -> PromptEncryptionService:
    """Get or create singleton prompt encryption service."""
    global _prompt_encryption_service
    if _prompt_encryption_service is None:
        _prompt_encryption_service = PromptEncryptionService()
    return _prompt_encryption_service
