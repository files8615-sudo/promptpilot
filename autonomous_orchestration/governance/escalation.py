import logging
from typing import Dict, Any
from policy_engine.runtime.evaluator import PolicyEvaluator

logger = logging.getLogger(__name__)

class HumanEscalationManager:
    """Enforces bounded autonomy by pausing execution and triggering human-in-the-loop approvals."""
    
    def __init__(self, webhook_url: str = "https://internal.enterprise.com/webhooks/approval"):
        self.webhook_url = webhook_url
        
    def enforce_bounds(self, context: Dict[str, Any], policy_ast) -> bool:
        """
        Evaluates the context against the policy. 
        If it requires human approval, execution is paused.
        """
        evaluator = PolicyEvaluator(context)
        result = evaluator.evaluate(policy_ast)
        
        if not result["allowed"]:
            logger.warning(f"Autonomy bounds exceeded. Reasons: {result['reasons']}")
            self.trigger_escalation(context, result['reasons'])
            return False
            
        return True
        
    def trigger_escalation(self, context: Dict[str, Any], reasons: list):
        """Triggers a webhook to an operations channel (e.g. Slack/PagerDuty) for manual approval."""
        logger.critical(f"ESCALATION REQUIRED: Pausing workflow {context.get('workflow_id')} for human review.")
        # Simulated webhook call
        payload = {
            "workflow_id": context.get("workflow_id"),
            "tenant_id": context.get("tenant_id"),
            "reasons": reasons,
            "action": "REQUIRE_APPROVAL"
        }
        logger.info(f"Webhook dispatched to {self.webhook_url} with payload {payload}")
        # In a real system, the workflow node transitions to state 'PAUSED_AWAITING_APPROVAL'
