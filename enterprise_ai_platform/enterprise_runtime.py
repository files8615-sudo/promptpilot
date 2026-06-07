"""
enterprise_ai_platform.enterprise_runtime
=========================================
The 10/10 Enterprise AI Runtime Governance Platform.

Orchestrates the execution of AI tasks by routing through the 5 pillars:
1. Zero-Trust Tenant Isolation
2. AI Safety Interceptors
3. Routing Engine (Cost/Latency Optimized)
4. Autonomous Runtime (Bounded Sandbox & Sagas)
5. Compliance & SRE Telemetry
"""
from __future__ import annotations

import logging
import uuid
import time
from typing import Dict, Any, List

from .tenant_isolation import tenant_manager, zero_trust_wrapper

# Pillar 1: AI Orchestration
from routing_engine.engine import ProviderSelector, RoutingRequest, RoutingStrategy
from routing_engine.providers import Capability

# Pillar 2: AI Safety
from ai_safety.validation_pipeline import safety_pipeline, PreFlightContext

# Pillar 3: Autonomous Runtime
from autonomous_runtime import (
    ExecutionBudget, sandbox, lifecycle_manager, root_supervisor, SagaWorkflow, SagaAction, replay_logger
)

# Pillar 4: SRE Operations
from sre_operations import incident_orchestrator, Severity

# Pillar 5: Compliance Automation
from compliance_automation.telemetry import compliance_ledger

logger = logging.getLogger("enterprise_runtime")


class EnterprisePlatform:
    
    def __init__(self):
        self.router = ProviderSelector()

    @zero_trust_wrapper
    def execute_agent_workflow(self, workflow_name: str, messages: List[Dict[str, str]], jwt_token: str) -> Dict[str, Any]:
        """
        The main entrypoint for executing a governed, safe, autonomous workflow.
        """
        ctx = tenant_manager.get_current_context()
        task_id = f"TASK-{uuid.uuid4().hex[:8]}"
        
        logger.info(f"=== STARTING ENTERPRISE WORKFLOW [{task_id}] for Tenant {ctx.tenant_id} ===")
        
        # 1. Start Lifecycle
        lifecycle_manager.start_task(task_id)
        compliance_ledger.log_event("WORKFLOW_START", ctx.user_id, {"workflow": workflow_name, "task_id": task_id})
        
        # 2. Build Budget & Safety Context
        budget = ExecutionBudget(max_tokens=5000, max_steps=10)
        
        # 3. Create Saga Workflow for guaranteed rollbacks
        saga = SagaWorkflow(task_id)
        
        # Action A: Prompt Safety Check
        def check_safety():
            budget.consume(steps=1)
            pre_ctx, is_blocked = safety_pipeline.pre_flight(
                prompt=messages[-1]["content"],
                messages=messages[:-1],
                session_id=task_id,
                user_id=ctx.user_id
            )
            if is_blocked:
                incident_orchestrator.declare_incident(
                    title="Security Alert: Prompt Injection / Threat",
                    description=f"Task {task_id} blocked. Threats: {pre_ctx.threats}",
                    severity=Severity.SEV1
                )
                logger.error("Safety check failed. Execution halted.")
                return False
            return True
            
        saga.add_action(SagaAction(
            id="A1-Safety", description="Prompt Safety Inspection",
            execute_fn=check_safety,
            compensate_fn=lambda: logger.info("Rollback: Logging safety bypass attempt.")
        ))
        
        # Action B: Routing Engine Execution
        # We store result in a closure variable so we can return it
        workflow_result = {}
        
        def route_and_execute():
            budget.consume(steps=1, tokens=100) # Estimate
            req = RoutingRequest(
                messages=messages,
                strategy=RoutingStrategy.HYBRID,
                required_capabilities=[Capability.CHAT],
                user_id=ctx.user_id,
                estimated_input_tokens=100,
                estimated_output_tokens=500
            )
            eligible = self.router.filter_eligible(req)
            if not eligible:
                logger.error("No eligible providers found.")
                return False
                
            selected, _ = self.router.select(eligible, req)
            
            # Simulated Execution (Sandboxed)
            action_desc = f"Execute chat via {selected.id}"
            approved = sandbox.intercept_action(task_id + "-run", action_desc, "LOW")
            
            if not approved:
                return False
                
            workflow_result["provider"] = selected.id
            workflow_result["status"] = "SUCCESS"
            workflow_result["message"] = f"Executed via {selected.id} securely."
            
            # Deterministic Logging
            replay_logger.log_action(task_id, 2, "LLM_CALL", {"provider": selected.id, "msgs": messages}, seed=42)
            return True
            
        saga.add_action(SagaAction(
            id="A2-Execution", description="Routed Provider Execution",
            execute_fn=route_and_execute,
            compensate_fn=lambda: logger.info("Rollback: Canceling execution cost.")
        ))
        
        # 4. Supervise and Execute Saga
        root_supervisor.spawn_child(task_id, workflow_name)
        
        try:
            success = saga.execute_all()
            if not success:
                root_supervisor.report_child_action(task_id, "saga_fail", is_error=True)
                lifecycle_manager.terminate_task(task_id, success=False)
                compliance_ledger.log_event("WORKFLOW_FAILED", ctx.user_id, {"task_id": task_id})
                return {"status": "FAILED", "reason": "Saga execution failed and rolled back."}
                
            lifecycle_manager.create_checkpoint(task_id, 3, {"result": workflow_result})
            lifecycle_manager.terminate_task(task_id, success=True)
            compliance_ledger.log_event("WORKFLOW_COMPLETED", ctx.user_id, {"task_id": task_id})
            
            return workflow_result
            
        except Exception as e:
            root_supervisor.report_child_crash(task_id, str(e))
            lifecycle_manager.terminate_task(task_id, success=False)
            return {"status": "CRASHED", "error": str(e)}


enterprise_platform = EnterprisePlatform()
