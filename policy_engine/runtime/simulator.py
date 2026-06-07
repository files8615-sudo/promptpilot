import logging
import copy
from typing import Dict, Any, List
from policy_engine.runtime.evaluator import PolicyEvaluator
from policy_engine.compiler.ast import PolicyAST

logger = logging.getLogger(__name__)

class GovernanceSimulator:
    """Simulation Engine for what-if policy testing and impact analysis."""
    
    def __init__(self, policies: List[PolicyAST]):
        self.policies = policies
        
    def simulate_impact(self, test_contexts: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Runs the policies against a batch of historical contexts to analyze impact."""
        total = len(test_contexts)
        allowed = 0
        denied = 0
        reasons = {}
        
        for ctx in test_contexts:
            # Sandboxed eval
            safe_ctx = copy.deepcopy(ctx)
            evaluator = PolicyEvaluator(safe_ctx)
            
            is_allowed = True
            for policy in self.policies:
                res = evaluator.evaluate(policy)
                if not res["allowed"]:
                    is_allowed = False
                    for r in res["reasons"]:
                        reasons[r] = reasons.get(r, 0) + 1
                    break
                    
            if is_allowed:
                allowed += 1
            else:
                denied += 1
                
        return {
            "total_evaluated": total,
            "allowed_count": allowed,
            "denied_count": denied,
            "deny_reasons": reasons
        }
