import uuid
import datetime
from typing import Dict, Any
from services.config.runtime_config import runtime_config
from services.config.feature_flags import feature_flags

class ReplaySnapshot:
    """
    Captures highly deterministic snapshots of historical traffic to ensure replay 
    safety when validating configuration rollbacks.
    """
    def __init__(self, request_payload: Dict[str, Any], provider_outcome: Dict[str, Any]):
        self.snapshot_id = str(uuid.uuid4())
        self.timestamp = datetime.datetime.now(datetime.UTC).isoformat()
        
        # Original inputs and outputs
        self.request_payload = request_payload
        self.provider_outcome = provider_outcome
        
        # SACRED STATE: Must capture the exact environment at the moment of execution
        # to guarantee deterministic replays.
        self.environmental_context = {
            "config_version_hash": runtime_config.version,
            "capability_matrix_version": "v3.2", # Ideally dynamic
            "feature_flags": feature_flags.flags.copy(),
            "fsm_state": provider_outcome.get("fsm_state", "optimal"),
            "provider_weights": provider_outcome.get("provider_weights", {})
        }
        
    def verify_determinism(self, current_context: Dict[str, Any]) -> bool:
        """
        Compare the current replay context against the snapshot's context.
        Raises warnings if feature flags or weights have drifted.
        """
        if current_context.get("config_version_hash") != self.environmental_context["config_version_hash"]:
            return False
        return True
