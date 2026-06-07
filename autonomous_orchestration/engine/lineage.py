import logging
import json
import time
from typing import Dict, Any

logger = logging.getLogger(__name__)

class LineageTracker:
    """Tracks the execution lineage of autonomous agents for auditing and provenance."""
    
    def __init__(self):
        # In a real enterprise system, this connects to CockroachDB
        self.lineage_store = []
        
    def record_execution(self, workflow_id: str, node_id: str, agent_id: str, input_state: Dict[str, Any], output_state: Dict[str, Any]):
        """Records a completed execution step."""
        record = {
            "workflow_id": workflow_id,
            "node_id": node_id,
            "agent_id": agent_id,
            "timestamp": time.time(),
            "input_hash": hash(json.dumps(input_state, sort_keys=True)),
            "output_hash": hash(json.dumps(output_state, sort_keys=True)),
            "mutations": list(output_state.keys() - input_state.keys())
        }
        self.lineage_store.append(record)
        logger.info(f"Recorded lineage for workflow {workflow_id} node {node_id}")

    def get_lineage(self, workflow_id: str) -> List[Dict[str, Any]]:
        """Retrieves the full execution history for a workflow."""
        return [r for r in self.lineage_store if r["workflow_id"] == workflow_id]
