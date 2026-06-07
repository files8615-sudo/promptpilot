"""
Output Token Governance — Limit and shape max output tokens per plan.
Provides adaptive caps under retry storms or economic degradation.
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

# Hard limits on completion/output tokens per request per plan
PLAN_OUTPUT_CAPS = {
    "free": 512,
    "free_byok": 1024,
    "pro": 2048,
    "team": 4096,
    "enterprise": 8192,
}

class OutputGovernor:
    """
    Enforces maximum output token allocation policies based on user tier and system pressure.
    Prevents catastrophic output inflation bills and limits heavy-tail generation costs.
    """
    def __init__(self, default_cap: int = 2048) -> None:
        self._default_cap = default_cap

    def get_max_output_tokens(
        self,
        plan_code: str,
        system_state: str = "NORMAL",
        is_retry_storm: bool = False,
        negative_margin: bool = False,
    ) -> int:
        plan = (plan_code or "free").lower().strip()
        
        # 1. Resolve base plan limit
        base_cap = PLAN_OUTPUT_CAPS.get(plan, self._default_cap)

        # 2. Apply Adaptive Caps based on pressure / storms / margin
        multiplier = 1.0

        if system_state in ("PRESSURED", "EMERGENCY"):
            multiplier *= 0.5  # Trim output allowance by 50%
            logger.debug("System state %s reduces output cap by 50%%", system_state)
            
        if is_retry_storm:
            multiplier *= 0.5  # Reduce by another 50% for retry storms
            logger.debug("Active retry storm reduces output cap by 50%%")

        if negative_margin:
            multiplier *= 0.7  # Reduce by 30% if tenant has negative margins
            logger.debug("Negative margin reduces output cap by 30%%")

        final_cap = max(128, int(base_cap * multiplier))
        logger.debug(
            "Output token governor plan=%s base=%d state=%s final_cap=%d",
            plan, base_cap, system_state, final_cap
        )
        return final_cap

_governor_instance: Optional[OutputGovernor] = None

def get_output_governor() -> OutputGovernor:
    global _governor_instance
    if _governor_instance is None:
        _governor_instance = OutputGovernor()
    return _governor_instance
