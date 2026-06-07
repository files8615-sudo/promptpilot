import logging
from typing import Dict, Any
from .checkpoints import WorkflowCheckpointStore
from .task_queue import WorkflowTaskQueue

logger = logging.getLogger(__name__)

class HumanApprovalGate:
    """
    Manages the resumption of workflows suspended for Human-in-the-Loop (HITL) review.
    Critical for enterprise safety (e.g., Code Deployment, Billing Overrides).
    """
    def __init__(self, checkpoint_store: WorkflowCheckpointStore, task_queue: WorkflowTaskQueue):
        self.checkpoints = checkpoint_store
        self.queue = task_queue

    async def inject_approval(self, workflow_id: str, node_id: str, approver_id: str, payload: Dict[str, Any]):
        """
        Called by the API layer when a human administrator approves a pending gate.
        """
        state = await self.checkpoints.load(workflow_id)
        if not state:
            raise ValueError(f"Workflow {workflow_id} not found.")
            
        if state["status"] != "SUSPENDED":
            raise ValueError(f"Workflow {workflow_id} is not suspended awaiting approval.")

        # Inject the human's response into the state context
        auth_key = f"approval_{node_id}"
        if "node_outputs" not in state:
            state["node_outputs"] = {}
            
        state["node_outputs"][auth_key] = {
            "approved_by": approver_id,
            "approved_payload": payload,
            "decision": "APPROVED"
        }
        
        # Switch back to running so the Executor loop can pick it up
        state["status"] = "RUNNING"
        
        # Save mutated state
        await self.checkpoints.save(workflow_id, state)
        
        # Requeue for background execution
        # tenant_id would typically be loaded from the workflow metadata
        await self.queue.enqueue(workflow_id, "unknown_tenant", {})
        
        logger.info(f"Human approval injected for workflow {workflow_id} at node {node_id} by {approver_id}. Workflow resumed.")
