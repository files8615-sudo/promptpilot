"""
policy_engine/crypto/signer.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Policy signing and verification using HMAC-SHA256.

Every compiled policy is signed at registration time. The signature is
verified before every evaluation to detect tampering.

Key rotation:
  - Supports dual-key window: old key + new key are both valid during rotation
  - Configured via GOVERNANCE_SIGNING_KEY (current) and GOVERNANCE_SIGNING_KEY_OLD (previous)
  - After rotation, GOVERNANCE_SIGNING_KEY_OLD should be retired after 24h
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

_CURRENT_KEY = os.getenv(
    "GOVERNANCE_SIGNING_KEY",
    "dev-signing-key-REPLACE-IN-PRODUCTION"
).encode()

_OLD_KEY_RAW = os.getenv("GOVERNANCE_SIGNING_KEY_OLD", "")
_OLD_KEY: Optional[bytes] = _OLD_KEY_RAW.encode() if _OLD_KEY_RAW else None

_ADMIN_KEY_1 = os.getenv("GOVERNANCE_ADMIN_KEY_1", "dev-admin-key-1-REPLACE-IN-PRODUCTION").encode()
_ADMIN_KEY_2 = os.getenv("GOVERNANCE_ADMIN_KEY_2", "dev-admin-key-2-REPLACE-IN-PRODUCTION").encode()
_ADMIN_KEY_3 = os.getenv("GOVERNANCE_ADMIN_KEY_3", "dev-admin-key-3-REPLACE-IN-PRODUCTION").encode()

if _CURRENT_KEY == b"dev-signing-key-REPLACE-IN-PRODUCTION":
    if not os.getenv("ALLOW_DEV_SIGNING_KEY"):
        logger.error(
            "GOVERNANCE_SIGNING_KEY is set to the insecure development default! "
            "Set GOVERNANCE_SIGNING_KEY to a cryptographically random value in production."
        )


@dataclass
class PolicySignature:
    policy_id: str
    source_hash: str
    compiled_hash: str
    signature: str
    signed_at: float
    key_hint: str
    algorithm: str = "HMAC-SHA256"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "policy_id": self.policy_id,
            "source_hash": self.source_hash,
            "compiled_hash": self.compiled_hash,
            "signature": self.signature,
            "signed_at": self.signed_at,
            "key_hint": self.key_hint,
            "algorithm": self.algorithm,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "PolicySignature":
        return cls(
            policy_id=d["policy_id"],
            source_hash=d["source_hash"],
            compiled_hash=d["compiled_hash"],
            signature=d["signature"],
            signed_at=d["signed_at"],
            key_hint=d["key_hint"],
            algorithm=d.get("algorithm", "HMAC-SHA256"),
        )


class PolicySigner:
    """Signs and verifies compiled policies with HMAC-SHA256 + dual-key rotation and multi-signature authorization."""

    def __init__(
        self,
        current_key: bytes = _CURRENT_KEY,
        old_key: Optional[bytes] = _OLD_KEY,
        admin_keys: list[bytes] = None,
    ):
        self._current_key = current_key
        self._old_key = old_key
        self._key_hint = self._current_key[:4].hex()
        self._admin_keys = admin_keys or [_ADMIN_KEY_1, _ADMIN_KEY_2, _ADMIN_KEY_3]

    def sign_policy(self, content: str, version: str = "1.0.0") -> str:
        """Signs a policy content string and returns a serialized envelope."""
        sig = hmac.new(self._current_key, content.encode(), hashlib.sha256).hexdigest()
        envelope = {
            "content": content,
            "version": version,
            "signature": sig,
            "key_hint": self._key_hint,
        }
        return json.dumps(envelope)

    def sign_policy_multisig(self, content: str, keys: list[bytes], version: str = "1.0.0") -> str:
        """Signs a policy content string with multiple admin keys and returns a serialized envelope."""
        signatures = []
        for key in keys:
            sig = hmac.new(key, content.encode(), hashlib.sha256).hexdigest()
            signatures.append({
                "signature": sig,
                "key_hint": key[:4].hex()
            })
        envelope = {
            "content": content,
            "version": version,
            "signatures": signatures,
        }
        return json.dumps(envelope)

    def verify_and_extract(self, envelope_str: str) -> Dict[str, Any]:
        """Verifies a signed envelope and extracts the content dict. Enforces dual-signature dual-control if 'signatures' is present."""
        try:
            envelope = json.loads(envelope_str)
        except Exception as exc:
            raise ValueError(f"Invalid envelope JSON: {exc}")
        
        content = envelope.get("content")
        if content is None:
            raise ValueError("Envelope is missing content")
            
        # Check for multi-signature envelope
        if "signatures" in envelope:
            signatures = envelope["signatures"]
            if not isinstance(signatures, list):
                raise ValueError("Envelope signatures must be a list")
            
            valid_keys_found = set()
            for sig_item in signatures:
                sig = sig_item.get("signature")
                if not sig:
                    continue
                # Find if any key in self._admin_keys matches this signature
                for idx, admin_key in enumerate(self._admin_keys):
                    expected_sig = hmac.new(admin_key, content.encode(), hashlib.sha256).hexdigest()
                    if hmac.compare_digest(expected_sig, sig):
                        valid_keys_found.add(idx)
                        break
            
            if len(valid_keys_found) < 2:
                raise ValueError(
                    f"Insufficient signatures: verified {len(valid_keys_found)} valid unique signatures, "
                    f"but at least 2 are required."
                )
            return envelope
            
        # Fallback to single signature
        sig = envelope.get("signature")
        if sig is None:
            raise ValueError("Envelope is missing signature")
            
        # Verify with current key
        expected_sig = hmac.new(self._current_key, content.encode(), hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected_sig, sig):
            return envelope
            
        # Verify with old key if available
        if self._old_key:
            expected_old_sig = hmac.new(self._old_key, content.encode(), hashlib.sha256).hexdigest()
            if hmac.compare_digest(expected_old_sig, sig):
                return envelope
                
        raise ValueError("Invalid policy signature (tampering detected)")

    def sign(self, policy_id: str, source_text: str, compiled_ir: Any) -> PolicySignature:
        source_hash = hashlib.sha256(source_text.encode()).hexdigest()
        compiled_hash = hashlib.sha256(
            json.dumps(compiled_ir, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        body = f"{policy_id}:{source_hash}:{compiled_hash}"
        signature = hmac.new(self._current_key, body.encode(), hashlib.sha256).hexdigest()
        return PolicySignature(
            policy_id=policy_id,
            source_hash=source_hash,
            compiled_hash=compiled_hash,
            signature=signature,
            signed_at=time.time(),
            key_hint=self._key_hint,
        )

    def verify(
        self,
        policy_id: str,
        source_text: str,
        compiled_ir: Any,
        sig: PolicySignature,
    ) -> Tuple[bool, str]:
        expected_source = hashlib.sha256(source_text.encode()).hexdigest()
        expected_compiled = hashlib.sha256(
            json.dumps(compiled_ir, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        if expected_source != sig.source_hash:
            return False, "source_hash_mismatch"
        if expected_compiled != sig.compiled_hash:
            return False, "compiled_hash_mismatch"
        body = f"{policy_id}:{sig.source_hash}:{sig.compiled_hash}"
        if hmac.compare_digest(
            hmac.new(self._current_key, body.encode(), hashlib.sha256).hexdigest(),
            sig.signature,
        ):
            return True, "valid:current_key"
        if self._old_key:
            if hmac.compare_digest(
                hmac.new(self._old_key, body.encode(), hashlib.sha256).hexdigest(),
                sig.signature,
            ):
                return True, "valid:old_key_rotation_window"
        return False, "signature_mismatch"

    def verify_from_dict(
        self, policy_id: str, source_text: str, compiled_ir: Any, sig_dict: Dict[str, Any]
    ) -> Tuple[bool, str]:
        try:
            return self.verify(policy_id, source_text, compiled_ir, PolicySignature.from_dict(sig_dict))
        except Exception as exc:
            return False, f"deserialization_error:{exc}"


_default_signer = PolicySigner()


def sign_policy(policy_id: str, source_text: str, compiled_ir: Any) -> Dict[str, Any]:
    return _default_signer.sign(policy_id, source_text, compiled_ir).to_dict()


def verify_policy(
    policy_id: str, source_text: str, compiled_ir: Any, sig_dict: Dict[str, Any]
) -> Tuple[bool, str]:
    return _default_signer.verify_from_dict(policy_id, source_text, compiled_ir, sig_dict)


def sign_policy_multisig(content: str, keys: list[bytes], version: str = "1.0.0") -> str:
    return _default_signer.sign_policy_multisig(content, keys, version)
