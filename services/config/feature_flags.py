import logging
from typing import Dict

logger = logging.getLogger(__name__)

class FeatureFlags:
    """
    Manages staged rollouts and emergency kill switches.
    """
    def __init__(self):
        self.flags: Dict[str, dict] = {}
        
    def is_enabled(self, flag_name: str, org_id: str = None) -> bool:
        flag = self.flags.get(flag_name, {})
        
        # Kill switch overrides everything
        if flag.get("kill_switch", False):
            return False
            
        # Specific org overrides
        if org_id and org_id in flag.get("org_overrides", []):
            return True
            
        # Percentage rollout (hash-based)
        rollout_pct = flag.get("rollout_pct", 0)
        if org_id and rollout_pct > 0:
            return self._hash_bucket(org_id) <= rollout_pct
            
        return flag.get("enabled", False)
        
    def _hash_bucket(self, key: str) -> int:
        return hash(key) % 100

feature_flags = FeatureFlags()
