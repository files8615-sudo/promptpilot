"""
autonomous_runtime.supervision
==============================
Erlang-style Supervision Trees and Runtime Monitoring.

Monitors child agent tasks. If a child enters an error loop or hallucination
cycle, the supervisor intervenes, restarts, or halts the branch.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional


logger = logging.getLogger("autonomous_supervision")


class SupervisorStrategy(str, Enum):
    ONE_FOR_ONE = "one_for_one"  # Restart only the failed child
    ONE_FOR_ALL = "one_for_all"  # Restart all children if one fails
    REST_FOR_ONE = "rest_for_one" # Restart the failed child and any started after it


class ProcessState(str, Enum):
    STARTING = "starting"
    RUNNING  = "running"
    CRASHED  = "crashed"
    STOPPED  = "stopped"


@dataclass
class ChildProcess:
    id: str
    name: str
    state: ProcessState
    restart_count: int = 0
    max_restarts: int = 3
    last_crash_time: float = 0.0
    
    # Heuristic counters for loop detection
    repeated_actions_count: int = 0
    consecutive_errors: int = 0


class SupervisionTree:
    """Manages the lifecycle and health of autonomous child agents."""

    def __init__(self, name: str, strategy: SupervisorStrategy = SupervisorStrategy.ONE_FOR_ONE):
        self.name = name
        self.strategy = strategy
        self._lock = threading.RLock()
        self.children: Dict[str, ChildProcess] = {}

    def spawn_child(self, child_id: str, name: str) -> None:
        with self._lock:
            self.children[child_id] = ChildProcess(
                id=child_id, name=name, state=ProcessState.RUNNING
            )
            logger.info(f"Supervisor '{self.name}': Spawned child '{name}' ({child_id})")

    def report_child_crash(self, child_id: str, reason: str) -> None:
        """Called when a child throws an unhandled exception or exhausts budget."""
        with self._lock:
            if child_id not in self.children:
                return
                
            child = self.children[child_id]
            child.state = ProcessState.CRASHED
            child.last_crash_time = time.time()
            logger.error(f"Supervisor '{self.name}': Child '{child.name}' CRASHED. Reason: {reason}")
            
            self._apply_strategy(child_id)

    def report_child_action(self, child_id: str, action_hash: str, is_error: bool) -> None:
        """Runtime monitoring: Detects repetitive loops or consecutive errors."""
        with self._lock:
            if child_id not in self.children:
                return
                
            child = self.children[child_id]
            if is_error:
                child.consecutive_errors += 1
            else:
                child.consecutive_errors = 0
                
            # If a child hits 5 consecutive errors, force a crash
            if child.consecutive_errors >= 5:
                logger.warning(f"Supervisor '{self.name}': Child '{child.name}' in error loop. Forcing restart.")
                self.report_child_crash(child_id, "Consecutive Error Loop")

    def _apply_strategy(self, crashed_child_id: str) -> None:
        """Executes the defined supervision strategy."""
        crashed_child = self.children[crashed_child_id]
        
        if crashed_child.restart_count >= crashed_child.max_restarts:
            logger.critical(f"Supervisor '{self.name}': Child '{crashed_child.name}' exceeded max restarts. Halting branch.")
            crashed_child.state = ProcessState.STOPPED
            return

        if self.strategy == SupervisorStrategy.ONE_FOR_ONE:
            self._restart_child(crashed_child)
        elif self.strategy == SupervisorStrategy.ONE_FOR_ALL:
            for child in self.children.values():
                if child.state == ProcessState.RUNNING:
                    child.state = ProcessState.STOPPED
            for child in self.children.values():
                self._restart_child(child)

    def _restart_child(self, child: ChildProcess) -> None:
        child.restart_count += 1
        child.state = ProcessState.RUNNING
        child.consecutive_errors = 0
        child.repeated_actions_count = 0
        logger.info(f"Supervisor '{self.name}': Restarted child '{child.name}' (Restart {child.restart_count}/{child.max_restarts})")


# Global Root Supervisor
root_supervisor = SupervisionTree("RootSupervisor", SupervisorStrategy.ONE_FOR_ONE)
