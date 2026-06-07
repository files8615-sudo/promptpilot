"""
Autonomous Runtime Package
==========================
Safe, enterprise-grade autonomous execution engine for AI agents.
"""

from .bounded_autonomy import (
    ExecutionBudget, BudgetExhaustedError, ActionIsolationSandbox, sandbox
)
from .execution_lifecycle import (
    ExecutionLifecycleManager, lifecycle_manager, Checkpoint, TaskState
)
from .supervision import (
    SupervisionTree, root_supervisor, SupervisorStrategy, ProcessState, ChildProcess
)
from .recovery import (
    SagaWorkflow, SagaAction, DeterministicReplayLogger, replay_logger, DeterministicLogEntry
)

__all__ = [
    # Bounded Autonomy
    "ExecutionBudget", "BudgetExhaustedError", "ActionIsolationSandbox", "sandbox",
    
    # Execution Lifecycle
    "ExecutionLifecycleManager", "lifecycle_manager", "Checkpoint", "TaskState",
    
    # Supervision
    "SupervisionTree", "root_supervisor", "SupervisorStrategy", "ProcessState", "ChildProcess",
    
    # Recovery
    "SagaWorkflow", "SagaAction", "DeterministicReplayLogger", "replay_logger", "DeterministicLogEntry"
]
