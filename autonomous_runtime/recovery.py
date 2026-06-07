"""
autonomous_runtime.recovery
===========================
Workflow Recovery, Rollback (Saga), and Deterministic Replay.

Provides mechanisms to undo specific agent actions if a workflow fails,
recover from checkpoints, and log deterministic traces for replay.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Any, Callable, Optional


logger = logging.getLogger("autonomous_recovery")


@dataclass
class SagaAction:
    id: str
    description: str
    execute_fn: Callable[..., bool]
    compensate_fn: Callable[..., bool]  # The rollback action
    is_executed: bool = False
    is_compensated: bool = False


class SagaWorkflow:
    """Manages a sequence of actions that can be rolled back if one fails."""
    
    def __init__(self, workflow_id: str):
        self.workflow_id = workflow_id
        self.actions: List[SagaAction] = []
        self.status = "PENDING"

    def add_action(self, action: SagaAction) -> None:
        self.actions.append(action)

    def execute_all(self, **context) -> bool:
        self.status = "RUNNING"
        for i, action in enumerate(self.actions):
            logger.info(f"Saga [{self.workflow_id}]: Executing action {action.id} ({action.description})")
            try:
                success = action.execute_fn(**context)
                if not success:
                    raise RuntimeError(f"Action {action.id} returned False")
                action.is_executed = True
            except Exception as e:
                logger.error(f"Saga [{self.workflow_id}]: Action {action.id} FAILED: {e}")
                self.status = "FAILED"
                self.rollback(failed_index=i, **context)
                return False
                
        self.status = "COMPLETED"
        return True

    def rollback(self, failed_index: int, **context) -> None:
        logger.warning(f"Saga [{self.workflow_id}]: Initiating ROLLBACK.")
        # Rollback in reverse order, starting from the one right before the failure
        for i in range(failed_index - 1, -1, -1):
            action = self.actions[i]
            if action.is_executed and not action.is_compensated:
                logger.warning(f"Saga [{self.workflow_id}]: Compensating {action.id}...")
                try:
                    action.compensate_fn(**context)
                    action.is_compensated = True
                except Exception as e:
                    logger.critical(f"Saga [{self.workflow_id}]: COMPENSATION FAILED for {action.id}: {e}")


@dataclass
class DeterministicLogEntry:
    timestamp: float
    task_id: str
    step: int
    action_type: str
    payload: Dict[str, Any]
    rng_seed: Optional[int] = None


class DeterministicReplayLogger:
    """Logs the exact sequence of inputs and API responses for debugging."""
    
    def __init__(self):
        self._lock = threading.RLock()
        self._logs: List[DeterministicLogEntry] = []

    def log_action(self, task_id: str, step: int, action_type: str, payload: Dict[str, Any], seed: int = None) -> None:
        with self._lock:
            entry = DeterministicLogEntry(
                timestamp=time.time(), task_id=task_id, step=step,
                action_type=action_type, payload=payload, rng_seed=seed
            )
            self._logs.append(entry)

    def get_trace(self, task_id: str) -> List[DeterministicLogEntry]:
        with self._lock:
            return sorted([log for log in self._logs if log.task_id == task_id], key=lambda x: x.step)

    def replay(self, task_id: str) -> None:
        """Simulate a deterministic replay of a task."""
        trace = self.get_trace(task_id)
        if not trace:
            logger.error(f"No trace found for task {task_id}")
            return
            
        logger.info(f"--- STARTING REPLAY FOR TASK {task_id} ---")
        for log in trace:
            logger.info(f"Step {log.step}: {log.action_type} (Seed: {log.rng_seed}) | Payload: {log.payload}")
        logger.info(f"--- REPLAY COMPLETE ---")


# Module-level singletons
replay_logger = DeterministicReplayLogger()
