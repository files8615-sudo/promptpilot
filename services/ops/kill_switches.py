import logging
from typing import Dict

logger = logging.getLogger(__name__)

# Master kill switch registry
# All switches default to ENABLED (False = not killed)
_KILL_SWITCHES: Dict[str, bool] = {
    "shadow_routing":         False,
    "swarm_execution":        False,
    "premium_escalation":     False,
    "telemetry_enrichment":   False,
    "websocket_broadcasting": False,
    "anomaly_clustering":     False,
    "memory_retrieval":       False,
    "provider_routing":       False,
    "billing_enforcement":    False,
}

def is_killed(feature: str) -> bool:
    """
    Check if a system feature has been emergency-disabled.
    Returns True if the kill switch is active (system should degrade gracefully).
    """
    state = _KILL_SWITCHES.get(feature, False)
    if state:
        logger.warning(f"[KILL SWITCH ACTIVE] Feature '{feature}' is DISABLED.")
    return state

def activate_kill_switch(feature: str, operator: str = "system"):
    """
    Globally disables a feature. Logs actor for audit trail.
    In production, this should also persist to Redis and broadcast via PubSub.
    """
    if feature not in _KILL_SWITCHES:
        raise ValueError(f"Unknown kill switch: {feature}")
    _KILL_SWITCHES[feature] = True
    logger.critical(f"[KILL SWITCH] '{feature}' ACTIVATED by {operator}. System degrading gracefully.")

def deactivate_kill_switch(feature: str, operator: str = "system"):
    """
    Re-enables a previously killed feature.
    """
    if feature not in _KILL_SWITCHES:
        raise ValueError(f"Unknown kill switch: {feature}")
    _KILL_SWITCHES[feature] = False
    logger.info(f"[KILL SWITCH] '{feature}' DEACTIVATED by {operator}. Feature restored.")

def get_all_switch_states() -> Dict[str, bool]:
    return _KILL_SWITCHES.copy()
