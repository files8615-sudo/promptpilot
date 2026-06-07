"""
sre_operations.chaos_engineering
================================
Chaos Engineering and Fault Injection.

Provides controlled fault injection (latency, errors) targeting specific components.
Includes strict Blast Radius Limiters to ensure experiments don't impact critical traffic.
"""
from __future__ import annotations

import logging
import random
import time
import threading
from dataclasses import dataclass
from typing import Optional, Callable


logger = logging.getLogger("sre_chaos")

# GLOBAL SAFETY LOCK - Must be explicitly enabled to inject faults
ENABLE_CHAOS_MODE = False


@dataclass
class ChaosExperiment:
    id: str
    target_component: str  # e.g., "routing_engine", "safety_pipeline", "provider:openai-gpt4o"
    fault_type: str        # "latency", "error", "drop"
    fault_probability: float # 0.0 to 1.0
    latency_ms: int = 0
    max_duration_sec: int = 300  # Blast radius limit: time
    max_affected_requests: int = 50 # Blast radius limit: count
    
    _start_time: float = 0
    _affected_count: int = 0

    def start(self):
        self._start_time = time.time()
        self._affected_count = 0
        logger.warning(f"CHAOS EXPERIMENT {self.id} STARTED on {self.target_component} ({self.fault_type})")

    def is_active(self) -> bool:
        if self._start_time == 0:
            return False
        if time.time() - self._start_time > self.max_duration_sec:
            return False
        if self._affected_count >= self.max_affected_requests:
            return False
        return True


class ChaosInjector:
    """Injects faults into the system for resilience testing."""

    def __init__(self):
        self._lock = threading.RLock()
        self.active_experiments: dict[str, ChaosExperiment] = {}

    def register_experiment(self, experiment: ChaosExperiment) -> None:
        if not ENABLE_CHAOS_MODE:
            logger.error("Attempted to register chaos experiment, but ENABLE_CHAOS_MODE is False. Denied.")
            return
            
        with self._lock:
            self.active_experiments[experiment.id] = experiment
            experiment.start()

    def halt_experiment(self, experiment_id: str) -> None:
        with self._lock:
            if experiment_id in self.active_experiments:
                logger.warning(f"CHAOS EXPERIMENT {experiment_id} HALTED manually.")
                del self.active_experiments[experiment_id]

    def halt_all(self) -> None:
        with self._lock:
            self.active_experiments.clear()
            logger.warning("ALL CHAOS EXPERIMENTS HALTED.")

    def intercept(self, component_name: str, is_critical_request: bool = False) -> None:
        """
        Called by system components (like routing_engine) before executing work.
        If a matching chaos experiment is active, it may inject a fault.
        """
        if not ENABLE_CHAOS_MODE:
            return

        # Blast Radius Limiter: Never inject chaos into known critical traffic (e.g. SEV1 incident mitigations)
        if is_critical_request:
            return

        with self._lock:
            # Cleanup expired
            to_remove = [ex_id for ex_id, ex in self.active_experiments.items() if not ex.is_active()]
            for ex_id in to_remove:
                logger.info(f"Chaos experiment {ex_id} auto-terminated (blast radius limit reached).")
                del self.active_experiments[ex_id]

            for ex in self.active_experiments.values():
                if ex.target_component == component_name or ex.target_component == "*":
                    if random.random() < ex.fault_probability:
                        ex._affected_count += 1
                        self._inject_fault(ex)

    def _inject_fault(self, experiment: ChaosExperiment) -> None:
        logger.info(f"Injecting {experiment.fault_type} fault into {experiment.target_component}")
        
        if experiment.fault_type == "latency":
            time.sleep(experiment.latency_ms / 1000.0)
        elif experiment.fault_type == "error":
            raise RuntimeError(f"Chaos Engineering Fault Injected: {experiment.id}")
        elif experiment.fault_type == "drop":
            # Silently drop by raising a specific internal exception caught upstream
            raise InterruptedError(f"Chaos Drop: {experiment.id}")


# Module-level singleton
chaos_injector = ChaosInjector()
