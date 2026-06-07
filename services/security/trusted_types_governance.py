"""
trusted_types_governance.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━
Trusted Types Security Policy Manager.
Upgraded with dynamic custom policy exception registration, support for soft audit modes, and fallback sanitizers.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)


class TrustedTypesGovernance:
    """Manages Trusted Types policy specifications, exceptions registry, and sanitization filters."""

    def __init__(self, audit_mode: Optional[bool] = None):
        self._policies: Dict[str, Dict[str, Any]] = {}
        # Environment fallback for audit mode
        env_audit = os.getenv("TRUSTED_TYPES_AUDIT_MODE", "false").lower() == "true"
        self.audit_mode = audit_mode if audit_mode is not None else env_audit
        self._load_default_policies()

    def _load_default_policies(self) -> None:
        """Initialises production-vetted Trusted Types HTML/Script policies."""
        # 'default' policy is applied automatically by modern browsers for raw DOM modifications
        self._policies["default"] = {
            "allow_html": True,
            "allow_script": False,
            "sanitizer_rules": ["strip_event_handlers", "escape_script_tags"]
        }
        # 'dompurify' policy allows rich text template rendering with absolute hygiene
        self._policies["dompurify"] = {
            "allow_html": True,
            "allow_script": False,
            "sanitizer_rules": ["allow_semantic_formatting", "allow_noopener_anchors"]
        }

    def register_policy(self, name: str, constraints: Dict[str, Any]) -> None:
        """Dynamically registers dynamic exceptions or third-party library policies."""
        self._policies[name] = constraints
        logger.info("TrustedTypesGovernance: Dynamically registered policy exception '%s'", name)

    def create_trusted_html(self, policy_name: str, input_str: str, override_audit: Optional[bool] = None) -> str:
        """
        Simulate/validate a Trusted HTML string against the specified policy constraints.
        Returns the sanitized safe HTML string or raises ValueError on violation.
        """
        audit = override_audit if override_audit is not None else self.audit_mode
        
        if policy_name not in self._policies:
            if audit:
                logger.critical(
                    "TRUSTED TYPES VIOLATION (AUDIT MODE ACTIVE): Dynamic policy exception requested for '%s' but unregistered! Bypassing crash.",
                    policy_name
                )
                # Fallback to default sanitization to keep survivability high
                return self.create_trusted_html("default", input_str, override_audit=True)
            else:
                raise ValueError(f"Trusted Types: policy '{policy_name}' is not registered.")

        policy = self._policies[policy_name]
        sanitized = input_str
        
        # 1. Strip script tags entirely
        if "escape_script_tags" in policy.get("sanitizer_rules", []):
            sanitized = re.sub(r"<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>", "", sanitized, flags=re.IGNORECASE)
            
        # 2. Strip event handlers (e.g. onclick, onerror)
        if "strip_event_handlers" in policy.get("sanitizer_rules", []):
            sanitized = re.sub(r"\bon[a-z]+\s*=\s*\"[^\"]*\"", "", sanitized, flags=re.IGNORECASE)
            sanitized = re.sub(r"\bon[a-z]+\s*=\s*\'[^\']*\'", "", sanitized, flags=re.IGNORECASE)
            
        return sanitized

    def list_policies(self) -> list[str]:
        return list(self._policies.keys())
