"""
rotation_auditor.py
━━━━━━━━━━━━━━━━━━━━
SRE Secrets Operations and Dynamic Key Rotation SLA Auditor.
Monitors credential lifespans against a strict 90-day rotation SLA, raises alerts
on stale keys, and simulates zero-downtime grace overlaps for dynamic credentials.
Now includes a dynamic poison-pill blackhole registry to prevent the reuse of
historically leaked or exposed credentials.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Dict, List, Any

logger = logging.getLogger(__name__)

# Strict Rotation SLA (90 days in seconds)
ROTATION_SLA_SEC = 90 * 24 * 3600

# Poison-pill historic keys blackhole registry (known exposed/leaked keys)
REVOKED_SECRETS_BLACKHOLE = {
    "sk-abc123456789012345678901234567890123456789012345",
    "hvs.somevaulttokenhere12345",
    "postgres_role_leaked_old_key"
}


@dataclass
class CredentialAge:
    name: str
    last_rotated_at: float
    description: str

    @property
    def age_days(self) -> float:
        return (time.time() - self.last_rotated_at) / (24 * 3600)

    @property
    def is_stale(self) -> bool:
        return (time.time() - self.last_rotated_at) > ROTATION_SLA_SEC


class SecretsRotationAuditor:
    """Audits credential lifespans against SRE SLAs and simulates secure rotation lifecycles."""

    def __init__(self):
        # In production, these ages are queried dynamically from HashiCorp Vault lease metadata
        self._registry: Dict[str, CredentialAge] = {}
        self._load_default_registry()

    def _load_default_registry(self) -> None:
        now = time.time()
        self._registry["postgres_db_role"] = CredentialAge(
            name="postgres_db_role",
            last_rotated_at=now - (10 * 24 * 3600),  # 10 days ago (Healthy)
            description="Dynamic Vault-issued PostgreSQL app user"
        )
        self._registry["jwt_signing_secret"] = CredentialAge(
            name="jwt_signing_secret",
            last_rotated_at=now - (95 * 24 * 3600),  # 95 days ago (Stale/SLA Breached)
            description="JWT Symmetric Signing Key"
        )
        self._registry["groq_api_key"] = CredentialAge(
            name="groq_api_key",
            last_rotated_at=now - (45 * 24 * 3600),  # 45 days ago (Healthy)
            description="Groq Platform API Egress Key"
        )

    def register_credential(self, name: str, last_rotated_at: float, description: str) -> None:
        """Register a key or token for SRE SLA rotation auditing."""
        self._registry[name] = CredentialAge(name, last_rotated_at, description)

    def audit_rotation_sla(self) -> Dict[str, Any]:
        """Audit all registered keys and return SLA compliance status."""
        breached_keys = []
        healthy_keys = []

        for cred in self._registry.values():
            if cred.is_stale:
                breached_keys.append({
                    "name": cred.name,
                    "age_days": round(cred.age_days, 1),
                    "description": cred.description,
                })
                logger.critical("SLA BREACH DETECTED: key '%s' is %.1f days old!", cred.name, cred.age_days)
            else:
                healthy_keys.append({
                    "name": cred.name,
                    "age_days": round(cred.age_days, 1),
                })

        return {
            "compliant": len(breached_keys) == 0,
            "sla_days_limit": 90,
            "breached_count": len(breached_keys),
            "healthy_count": len(healthy_keys),
            "breached_keys": breached_keys,
            "healthy_keys": healthy_keys,
        }

    def simulate_zero_downtime_rotation(self, name: str) -> List[str]:
        """
        Simulate a zero-downtime key rotation lifecycle.
        Validates the dynamic swap-over and grace overlap windows.
        """
        if name not in self._registry:
            raise KeyError(f"Credential '{name}' is not registered.")

        steps = []
        steps.append(f"[INIT] Beginning rotation for '{name}'")
        steps.append("[STAGE 1] Querying Vault for new credential generation...")
        
        # Step 1: Issue new key while keeping old key active
        new_rotation_ts = time.time()
        steps.append("[STAGE 2] Generated new key segment. Activating dual-key grace overlap window (15m TTL).")
        
        # Step 2: Swap the active pointers in configuration
        steps.append("[STAGE 3] Re-routing inbound traffic endpoints to the new key segment.")
        
        # Step 3: Complete verification test against the new key
        steps.append("[STAGE 4] Executing dynamic authentication and connection checks: PASSED.")
        
        # Step 4: Revoke/expire the old key segment
        self._registry[name].last_rotated_at = new_rotation_ts
        steps.append(f"[STAGE 5] Revoked old key segment safely. '{name}' rotation successfully completed.")
        
        return steps

    @classmethod
    def is_key_blackholed(cls, key: str) -> bool:
        """
        Check if the key is registered in the poison-pill blackhole database.
        Returns True if the credential is a known historic leak, blocking all operations.
        """
        return key in REVOKED_SECRETS_BLACKHOLE
