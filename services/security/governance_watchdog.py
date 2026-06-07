"""
governance_watchdog.py
━━━━━━━━━━━━━━━━━━━━━━
Governance-of-Governance self-integrity auditing watchdog.
Supervises SRE security subsystems, monitoring key rotation SLA registers,
dependency verifiers, and rate limiter caches to prevent silent failures.
"""
from __future__ import annotations

import logging
from typing import Dict, Any

logger = logging.getLogger(__name__)


class GovernanceWatchdog:
    """Supervises health and state integrity of other security governance engines."""

    def __init__(self):
        self.last_run_healthy = True

    def check_security_systems_health(self) -> Dict[str, Any]:
        """
        Runs rigorous verification across rotation engines, dependency states,
        and topology obfuscators. Falls back to hardcoded safety parameters if anomalies occur.
        """
        issues = []
        
        # 1. Verify rotation auditor integrity
        try:
            from services.security.rotation_auditor import SecretsRotationAuditor
            auditor = SecretsRotationAuditor()
            audit_res = auditor.audit_rotation_sla()
            # If the auditor returns no active keys, that represents a silent registry failure!
            if audit_res.get("healthy_count", 0) + audit_res.get("breached_count", 0) == 0:
                issues.append("Rotation auditor registry contains zero keys (potential dynamic leak or corruption).")
        except Exception as exc:
            issues.append(f"Failed to import/execute SecretsRotationAuditor: {exc}")

        # 2. Verify topology obfuscator integrity
        try:
            from services.security.topology_governance import TopologyGovernance
            test_map = {"openai_gpt4o": "test"}
            obf = TopologyGovernance.obfuscate(test_map)
            if obf.get("tier_extreme") != "test":
                issues.append("Topology obfuscator translation mapping is corrupted or drifted.")
        except Exception as exc:
            issues.append(f"Failed to verify TopologyGovernance: {exc}")

        # 3. Verify rate limiter local config fallback readiness
        try:
            from secure_config import get_secure_config
            cfg = get_secure_config()
            if not cfg:
                issues.append("Secure configuration subsystem returned empty settings payload.")
        except Exception as exc:
            issues.append(f"Failed to check secure configuration state: {exc}")

        is_healthy = len(issues) == 0
        self.last_run_healthy = is_healthy

        if not is_healthy:
            logger.critical("GOVERNANCE SELF-INTEGRITY WATCHDOG DETECTED SYSTEM FAILURES: %s", issues)
            return {
                "healthy": False,
                "issues": issues,
                "recommended_action": "activate_conservative_override",
                "override_settings": {
                    "PLATFORM_ENFORCEMENT_SEVERITY": "strict-enforce",
                    "RATE_LIMIT_BUCKET_SIZE_MULTIPLIER": 0.5  # Halve allowed request burst caps as an active safeguard
                }
            }

        return {
            "healthy": True,
            "issues": [],
            "recommended_action": "none"
        }
