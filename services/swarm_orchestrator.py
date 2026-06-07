import asyncio
import logging
import json
import uuid
from typing import Any, Dict, List, Optional, AsyncGenerator
from pydantic import BaseModel, Field
from services.redis_client_wrapper import get_redis
from schemas.v3_events import SwarmEventPayload

logger = logging.getLogger(__name__)

class WorkflowStep(BaseModel):
    id: str = Field(..., description="Unique identifier for the step")
    agent_type: str = Field(..., description="Type of agent, e.g., Planner, Researcher, Coder")
    input_type: str = Field(default="text", description="Input modality, e.g., 'text', 'audio', or 'video'")
    dependencies: List[str] = Field(default_factory=list, description="IDs of steps that must complete before this one")
    parameters: Dict[str, Any] = Field(default_factory=dict, description="Configuration for the agent")

class WorkflowDefinition(BaseModel):
    id: str = Field(..., description="Unique identifier for the workflow")
    name: str = Field(..., description="Human-readable name of the workflow")
    steps: List[WorkflowStep] = Field(..., description="DAG of agent steps to execute")

class WorkflowResult(BaseModel):
    workflow_id: str
    status: str
    final_output: Dict[str, Any]
    step_results: Dict[str, Any]

class StepStatus(BaseModel):
    step_id: str
    status: str = Field(..., description="Status of the step: pending, running, completed, failed")
    message: str
    output: Optional[Dict[str, Any]] = None

class SwarmOrchestrator:
    def __init__(self):
        self.redis = get_redis()
        
    async def _execute_single_step(self, step: WorkflowStep, context: Dict[str, Any]) -> Dict[str, Any]:
        """
        Simulate the execution of a single agent step.
        """
        logger.info(f"Starting execution of step {step.id} ({step.agent_type})")
        
        if step.input_type in ["audio", "video"]:
            logger.info(f"Routing non-text modality ({step.input_type}) for step {step.id}")
        
        # Simulate processing time based on agent type
        process_time = 1.0 if step.agent_type == "Coder" else 0.5
        await asyncio.sleep(process_time)
        
        # Mocking an actual agent call output
        result = {
            "agent": step.agent_type,
            "processed_data": f"Task completed using parameters {step.parameters}",
            "resolved_dependencies": list(context.keys())
        }
        
        logger.info(f"Completed execution of step {step.id}")
        return result

    async def execute_workflow(
        self, 
        workflow_definition: dict, 
        initial_payload: dict,
        execution_id: str,
        tenant_id: str,
        correlation_id: str
    ) -> None:
        """
        Execute a DAG of agent steps in the background and publish to Redis Stream.
        Includes execution safety limits.
        """
        try:
            workflow = WorkflowDefinition(**workflow_definition)
        except Exception as e:
            logger.error(f"Invalid workflow definition: {e}")
            await self._publish_event(execution_id, tenant_id, correlation_id, "swarm.error", "failed", message=str(e))
            return
            
        # SAFETY LIMITS
        if len(workflow.steps) > 20:
            await self._publish_event(execution_id, tenant_id, correlation_id, "swarm.error", "failed", message="Max agents per swarm exceeded (limit 20)")
            return

        logger.info(f"Starting workflow {workflow.name} ({workflow.id}) Exec ID: {execution_id}")
        
        await self._publish_event(execution_id, tenant_id, correlation_id, "swarm.started", "started", message="Workflow initialized")
        
        try:
            # Enforce 300s max duration
            await asyncio.wait_for(self._run_loop(workflow, initial_payload, execution_id, tenant_id, correlation_id), timeout=300.0)
        except asyncio.TimeoutError:
            logger.error(f"Swarm {execution_id} timed out")
            await self._publish_event(execution_id, tenant_id, correlation_id, "swarm.error", "failed", message="Execution timed out (300s limit)")
        except Exception as e:
            logger.error(f"Swarm {execution_id} failed: {e}")
            await self._publish_event(execution_id, tenant_id, correlation_id, "swarm.error", "failed", message=f"Internal error: {e}")
        finally:
            await self._publish_event(execution_id, tenant_id, correlation_id, "swarm.finished", "stream_closed")

    async def _publish_event(self, exec_id, tenant, corr_id, evt_type, status, node_id=None, message=None, explainability=None):
        payload = SwarmEventPayload(
            event_type=evt_type,
            correlation_id=corr_id,
            execution_id=exec_id,
            tenant_id=tenant,
            node_id=node_id,
            status=status,
            message=message,
            explainability=explainability
        )
        try:
            await self.redis.xadd(f"swarm_events:{exec_id}", {"data": payload.model_dump_json()})
            # Also publish for real-time pubsub listeners if needed
            await self.redis.publish(f"swarm_pubsub:{exec_id}", payload.model_dump_json())
        except Exception as e:
            logger.error(f"Failed to publish SSE event to Redis: {e}") # Decoupling! Routing continues even if observability dies.

    async def _run_loop(self, workflow, initial_payload, exec_id, tenant, corr_id):
        step_results: Dict[str, Any] = {"initial": initial_payload}
        completed_steps = set()
        in_progress = set()
        
        all_steps = {step.id: step for step in workflow.steps}
        remaining_steps = set(all_steps.keys())
        
        while remaining_steps:
            ready_steps = [
                step_id for step_id in remaining_steps
                if all(dep in completed_steps for dep in all_steps[step_id].dependencies)
                and step_id not in in_progress
            ]
            
            if not ready_steps and in_progress:
                await asyncio.sleep(0.1)
                continue
            elif not ready_steps and not in_progress:
                error_msg = f"Workflow deadlock detected. Unresolved dependencies for: {remaining_steps}"
                logger.error(error_msg)
                yield {"workflow_id": workflow.id, "status": "failed", "error": error_msg}
                return
                
            for step_id in ready_steps:
                step = all_steps[step_id]
                in_progress.add(step_id)
                
                await self._publish_event(
                    exec_id, tenant, corr_id, "swarm.node.running", "running",
                    node_id=step_id,
                    message=f"Agent {step.agent_type} is processing"
                )
                
                try:
                    context = {dep: step_results.get(dep) for dep in step.dependencies}
                    if not context:
                        context = {"initial": initial_payload}
                        
                    result = await self._execute_single_step(step, context)
                    
                    step_results[step_id] = result
                    completed_steps.add(step_id)
                    remaining_steps.remove(step_id)
                    in_progress.remove(step_id)
                    
                    await self._publish_event(
                        exec_id, tenant, corr_id, "swarm.node.completed", "completed",
                        node_id=step_id,
                        explainability={"routing_confidence": 0.98, "cache_hit": False}
                    )
                    
                except Exception as e:
                    logger.error(f"Error in step {step_id}: {e}")
                    await self._publish_event(
                        exec_id, tenant, corr_id, "swarm.node.failed", "failed",
                        node_id=step_id, message=str(e)
                    )
                    return
        
        
        logger.info(f"Workflow {workflow.name} completed successfully")
        # Final event published in finally block of execute_workflow
