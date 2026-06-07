import logging
from typing import Dict, Any

logger = logging.getLogger(__name__)

class SemVerGovernance:
    """
    Enforces strict Deprecation Policies and Semantic Versioning.
    Tracks usage of deprecated fields and emits warnings before hard removal.
    """
    
    def check_request(self, payload: Dict[str, Any], version: str):
        """
        Validates incoming requests against the API versioning rules.
        """
        major, minor, patch = self._parse_version(version)
        
        # Example: `max_cost` was deprecated in v1.1.0, replaced by `budget_usd`
        if major == 1 and minor >= 1:
            if "max_cost" in payload:
                logger.warning(
                    "[DEPRECATION WARNING] Field 'max_cost' is deprecated as of v1.1.0. "
                    "It will be removed in v2.0.0. Please migrate to 'budget_usd'."
                )
                
    def _parse_version(self, version: str) -> tuple:
        parts = version.replace("v", "").split(".")
        return int(parts[0]), int(parts[1]), int(parts[2])
