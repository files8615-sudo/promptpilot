"""
autonomous_runtime.bounded_autonomy
===================================
Execution Budgeting and Action Isolation.

Enforces hard boundaries on agent execution (tokens, steps, time) and
sandboxes external side-effects behind an approval layer.
"""
from __future__ import annotations

import time
import logging
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Any, Callable, Tuple, Optional


logger = logging.getLogger("autonomous_budget")


class BudgetExhaustedError(Exception):
    """Raised when an agent exceeds its assigned execution budget."""
    pass


@dataclass
class ExecutionBudget:
    max_tokens: int = 100_000
    max_steps: int = 50
    max_execution_time_sec: int = 3600
    max_api_calls: int = 200
    
    # Trackers
    tokens_used: int = 0
    steps_taken: int = 0
    api_calls_made: int = 0
    start_time: float = field(default_factory=time.time)

    def consume(self, tokens: int = 0, steps: int = 0, api_calls: int = 0) -> None:
        self.tokens_used += tokens
        self.steps_taken += steps
        self.api_calls_made += api_calls
        self.check_limits()

    def check_limits(self) -> None:
        if self.tokens_used > self.max_tokens:
            raise BudgetExhaustedError(f"Token budget exhausted ({self.tokens_used} > {self.max_tokens})")
        if self.steps_taken > self.max_steps:
            raise BudgetExhaustedError(f"Step budget exhausted ({self.steps_taken} > {self.max_steps})")
        if self.api_calls_made > self.max_api_calls:
            raise BudgetExhaustedError(f"API call budget exhausted ({self.api_calls_made} > {self.max_api_calls})")
        if (time.time() - self.start_time) > self.max_execution_time_sec:
            raise BudgetExhaustedError("Time budget exhausted")


class ActionIsolationSandbox:
    """
    Intercepts agent actions. 
    If unapproved, it pauses the execution thread waiting for approval.
    """
    
    def __init__(self):
        self._lock = threading.RLock()
        # Maps action_id -> threading.Event (to wait on)
        self._pending_actions: Dict[str, threading.Event] = {}
        # Maps action_id -> boolean (approved or not)
        self._action_results: Dict[str, bool] = {}

    def intercept_action(self, action_id: str, action_desc: str, risk_level: str) -> bool:
        """
        Agent calls this before doing a real action.
        Returns True if allowed to proceed, False if denied.
        """
        # If low risk, auto-approve
        if risk_level == "LOW":
            logger.debug(f"Action {action_id} auto-approved (LOW risk).")
            return True

        logger.warning(f"Action {action_id} intercepted ({risk_level}). Awaiting approval: {action_desc}")
        event = threading.Event()
        
        with self._lock:
            self._pending_actions[action_id] = event
            
        # Block thread waiting for human/supervisor approval
        # In a real system, there's a timeout here
        event.wait(timeout=300) # Wait up to 5 minutes
        
        with self._lock:
            if action_id in self._action_results:
                result = self._action_results.pop(action_id)
                del self._pending_actions[action_id]
                return result
            else:
                # Timeout
                logger.error(f"Action {action_id} timed out waiting for approval. Denied.")
                del self._pending_actions[action_id]
                return False

    def provide_approval(self, action_id: str, approved: bool) -> None:
        """Called by UI or Supervisor agent to unblock the thread."""
        with self._lock:
            if action_id in self._pending_actions:
                self._action_results[action_id] = approved
                self._pending_actions[action_id].set()
                logger.info(f"Action {action_id} {'APPROVED' if approved else 'DENIED'} by supervisor.")
            else:
                logger.warning(f"Attempted to approve unknown/expired action: {action_id}")


# Module-level singletons
sandbox = ActionIsolationSandbox()
