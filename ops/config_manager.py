import logging
from typing import Dict, Any, List
import json

logger = logging.getLogger(__name__)

class ConfigurationManager:
    """Manages Safe Mode and One-Click Rollbacks for Operational Simplicity."""
    
    def __init__(self):
        self.history: List[Dict[str, Any]] = []
        self.current_config: Dict[str, Any] = {}
        
    def deploy_config(self, config: Dict[str, Any]) -> str:
        """Deploys a new routing config, saving the old one for rollback."""
        if self.current_config:
            self.history.append(self.current_config)
            
        self.current_config = config
        version_id = f"v{len(self.history) + 1}"
        logger.info(f"Deployed new configuration {version_id}")
        return version_id
        
    def rollback(self) -> Dict[str, Any]:
        """One-click rollback to the previous known-good state."""
        if not self.history:
            raise ValueError("No configuration history available for rollback.")
            
        previous_config = self.history.pop()
        self.current_config = previous_config
        logger.warning(f"Rolled back to previous configuration.")
        return self.current_config
        
    def check_health_and_auto_revert(self, error_rate_pct: float, threshold_pct: float = 5.0):
        """Auto-revert logic if a new config causes massive failures."""
        if error_rate_pct > threshold_pct:
            logger.critical(f"Error rate {error_rate_pct}% exceeds safe threshold {threshold_pct}%! Auto-reverting...")
            self.rollback()
            return True
        return False
