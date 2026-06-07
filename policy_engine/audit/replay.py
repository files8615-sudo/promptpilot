import logging
import json
from typing import List, Dict, Any
from policy_engine.runtime.evaluator import PolicyEvaluator
from policy_engine.compiler.ast import PolicyAST

logger = logging.getLogger(__name__)

class AuditReplayEngine:
    """Reconstructs state and replays historical execution logs to verify policy outcomes."""
    
    def __init__(self, policies: List[PolicyAST]):
        self.policies = policies
        
    def replay_audit_log(self, audit_log_path: str) -> bool:
        """
        Reads a historical audit log (simulated as JSON Lines) and replays it.
        Returns True if the current policies result in the same outcome.
        """
        success = True
        try:
            with open(audit_log_path, 'r') as f:
                for line_num, line in enumerate(f, 1):
                    if not line.strip():
                        continue
                    
                    record = json.loads(line)
                    context = record.get("context", {})
                    historical_decision = record.get("allowed", False)
                    
                    # Re-evaluate with current policies
                    evaluator = PolicyEvaluator(context)
                    current_allowed = True
                    for policy in self.policies:
                        res = evaluator.evaluate(policy)
                        if not res["allowed"]:
                            current_allowed = False
                            break
                            
                    if current_allowed != historical_decision:
                        logger.error(f"Replay divergence at line {line_num}: Historical was {historical_decision}, but current evaluates to {current_allowed}.")
                        success = False
                        
            return success
        except FileNotFoundError:
            logger.error(f"Audit log file not found: {audit_log_path}")
            return False
