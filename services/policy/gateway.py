from __future__ import annotations

import os
import logging
from typing import Dict, Any

logger = logging.getLogger(__name__)


class PolicyGateway:
    """Minimal policy enforcement gateway stub.

    Production: integrate with OPA/Rego or a centralized PDP. This stub
    provides the integration points and audit logging.
    """

    def __init__(self):
        self.enabled = os.getenv("POLICY_GATEWAY_ENABLED", "false").lower() in ("1", "true")

    async def evaluate(self, policy_name: str, context: Dict[str, Any]) -> Dict[str, Any]:
        # Example result: {"allow": True, "reason": "stub-allow"}
        logger.debug("Policy evaluate: %s context=%s", policy_name, context)
        if not self.enabled:
            return {"allow": True, "reason": "disabled-stub"}

        # TODO: call OPA / Rego / remote PDP here.
        # For now, allow and record the context for auditing.
        return {"allow": True, "reason": "stub-allow"}


_gateway = PolicyGateway()


def get_policy_gateway() -> PolicyGateway:
    return _gateway
