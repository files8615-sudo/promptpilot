"""
autonomous_runtime.execution_lifecycle
======================================
Agent Checkpoints and Approval Escalation.

Provides the ability to checkpoint an agent's memory/scratchpad state,
allowing it to be paused and resumed later. Handles the escalation workflow.
"""
from __future__ import annotations

import time
import uuid
import logging
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Any, Optional

from .bounded_autonomy import sandbox


logger = logging.getLogger("autonomous_lifecycle")


class TaskState(str, Enum):
    RUNNING          = "running"
    WAITING_APPROVAL = "waiting_approval"
    PAUSED           = "paused"
    COMPLETED        = "completed"
    FAILED           = "failed"


@dataclass
class Checkpoint:
    id: str
    task_id: str
    step_number: int
    memory_snapshot: Dict[str, Any]
    timestamp: float = field(default_factory=time.time)


class ExecutionLifecycleManager:
    """Manages the state and lifecycle of autonomous agent tasks."""

    def __init__(self):
        self._lock = threading.RLock()
        self._checkpoints: Dict[str, Checkpoint] = {}
        self._task_states: Dict[str, TaskState] = {}

    def start_task(self, task_id: str) -> None:
        with self._lock:
            self._task_states[task_id] = TaskState.RUNNING
            logger.info(f"Task {task_id} STARTED.")

    def create_checkpoint(self, task_id: str, step: int, memory: Dict[str, Any]) -> str:
        """Snapshots the agent's internal state so it can be recovered later."""
        cp_id = f"CP-{task_id}-{step}-{int(time.time())}"
        with self._lock:
            self._checkpoints[cp_id] = Checkpoint(
                id=cp_id, task_id=task_id, step_number=step, memory_snapshot=memory
            )
            logger.debug(f"Checkpoint created: {cp_id}")
        return cp_id

    def get_latest_checkpoint(self, task_id: str) -> Optional[Checkpoint]:
        with self._lock:
            task_cps = [cp for cp in self._checkpoints.values() if cp.task_id == task_id]
            if not task_cps:
                return None
            return sorted(task_cps, key=lambda x: x.step_number)[-1]

    def request_escalation(self, task_id: str, action_desc: str) -> bool:
        """
        Escalates a high-risk action. Puts task into WAITING_APPROVAL,
        then calls the ActionIsolationSandbox.
        """
        with self._lock:
            if self._task_states.get(task_id) != TaskState.RUNNING:
                logger.error(f"Cannot escalate task {task_id} in state {self._task_states.get(task_id)}")
                return False
                
            self._task_states[task_id] = TaskState.WAITING_APPROVAL
            
        logger.warning(f"Task {task_id} ESCALATED. Waiting for approval on: {action_desc}")
        
        # This blocks until human or supervisor responds
        action_id = f"ACT-{uuid.uuid4().hex[:8]}"
        approved = sandbox.intercept_action(action_id, action_desc, "HIGH")
        
        with self._lock:
            if approved:
                self._task_states[task_id] = TaskState.RUNNING
                logger.info(f"Task {task_id} resumed (Approved)")
            else:
                self._task_states[task_id] = TaskState.FAILED
                logger.error(f"Task {task_id} aborted (Denied)")
                
        return approved

    def terminate_task(self, task_id: str, success: bool = True) -> None:
        with self._lock:
            self._task_states[task_id] = TaskState.COMPLETED if success else TaskState.FAILED
            logger.info(f"Task {task_id} terminated. Success: {success}")


# Module-level singleton
lifecycle_manager = ExecutionLifecycleManager()
