import asyncio
import logging
from typing import Dict, Any, List
from pydantic import BaseModel
from .checkpoints import WorkflowCheckpointStore

logger = logging.getLogger(__name__)

class WorkflowNode(BaseModel):
    node_id: str
    action_type: str # e.g., 'llm_call', 'tool_execution', 'human_approval'
    dependencies: List[str] = []
    payload: Dict[str, Any] = {}

class WorkflowGraph(BaseModel):
    workflow_id: str
    tenant_id: str
    nodes: List[WorkflowNode]

class WorkflowExecutor:
    """
    DAG Execution Engine for long-running AI orchestration.
    Capable of executing multi-step graphs, handling dependencies,
    and pausing for external state requirements (HITL).
    """
    def __init__(self, checkpoint_store: WorkflowCheckpointStore):
        self.checkpoints = checkpoint_store

    async def execute(self, graph: WorkflowGraph):
        logger.info(f"Starting workflow {graph.workflow_id} for tenant {graph.tenant_id}")
        
        # Load state if resuming from a crash or pause
        state = await self.checkpoints.load(graph.workflow_id)
        if not state:
            state = {"completed_nodes": [], "node_outputs": {}, "status": "RUNNING"}
            await self.checkpoints.save(graph.workflow_id, state)

        # DAG Resolution loop
        while state["status"] == "RUNNING":
            runnable_nodes = [
                n for n in graph.nodes 
                if n.node_id not in state["completed_nodes"] and 
                   all(dep in state["completed_nodes"] for dep in n.dependencies)
            ]

            if not runnable_nodes:
                if len(state["completed_nodes"]) == len(graph.nodes):
                    state["status"] = "COMPLETED"
                    logger.info(f"Workflow {graph.workflow_id} completed successfully.")
                else:
                    state["status"] = "DEADLOCK"
                    logger.error(f"Workflow {graph.workflow_id} deadlocked!")
                break

            # Execute runnables concurrently
            tasks = [self._execute_node(node, state, graph) for node in runnable_nodes]
            results = await asyncio.gather(*tasks)
            
            for res in results:
                if res["status"] == "SUSPENDED":
                    state["status"] = "SUSPENDED"
                    logger.info(f"Workflow {graph.workflow_id} suspended at node {res['node_id']}")
                    break
                
                state["completed_nodes"].append(res["node_id"])
                state["node_outputs"][res["node_id"]] = res["output"]

            # Checkpoint after every layer
            await self.checkpoints.save(graph.workflow_id, state)
            
            if state["status"] == "SUSPENDED":
                break

    async def _execute_node(self, node: WorkflowNode, current_state: Dict, graph: WorkflowGraph) -> Dict:
        """
        Executes a single node. In a production system, this dispatches to
        specialized handlers (e.g., the routing engine, tool executors).
        """
        logger.debug(f"Executing node {node.node_id} ({node.action_type})...")
        
        if node.action_type == "human_approval":
            # If the approval token isn't in the state, we must suspend.
            if f"approval_{node.node_id}" not in current_state.get("node_outputs", {}):
                return {"node_id": node.node_id, "status": "SUSPENDED", "output": None}

        # Simulate execution
        await asyncio.sleep(0.1) 
        return {"node_id": node.node_id, "status": "SUCCESS", "output": {"result": "ok"}}
