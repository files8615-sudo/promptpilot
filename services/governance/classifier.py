from __future__ import annotations

import logging
from typing import Dict

logger = logging.getLogger(__name__)

# Basic action severity mapping. In production this would be data-driven.
DEFAULT_SEVERITY = {
    'delete_user_data': 'high',
    'export_audit': 'high',
    'modify_policy': 'high',
    'create_integration': 'medium',
    'run_analysis': 'low',
}

# Capability restrictions: map capability name to allowed actions (simple whitelist)
CAPABILITY_ALLOWLIST = {
    'read_only_token': ['run_analysis'],
    'admin_token': ['*'],
}


def classify_action(action: str) -> str:
    return DEFAULT_SEVERITY.get(action, 'low')


def capability_allows(capability: str, action: str) -> bool:
    allowed = CAPABILITY_ALLOWLIST.get(capability)
    if not allowed:
        return False
    if '*' in allowed:
        return True
    return action in allowed
