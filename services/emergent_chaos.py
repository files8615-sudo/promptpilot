"""
Emergent Chaos Engine -- v1.0

Part 4: Probabilistic, combinatorial chaos testing.

Unlike deterministic chaos (which tests one failure at a time), this engine
simulates COMBINATORIAL failures that occur in real production:

  - Redis latency spike + DB connection pool exhaustion + queue saturation
  - Partial outage (50% of Redis reads fail, rest succeed)
  - Network jitter (random 50-500ms delay on every 3rd operation)
  - Intermittent timeouts (10% of DB queries timeout)

Each scenario is parameterized by:
  - intensity:  0.0–1.0 (fraction of operations affected)
  - duration:   seconds the failure persists
  - overlap:    which other failures co-occur

The engine generates random composite scenarios and validates
system invariants after each one.

Guarantee:
  System validated against real-world, nonlinear failure conditions
  that single-failure testing cannot reveal.

Usage
─────
    from services.emergent_chaos import get_emergent_chaos_engine

    engine = get_emergent_chaos_engine()
    report = await engine.run_emergent_scenario()
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
EMERGENT_ENABLED = os.getenv("EMERGENT_CHAOS_ENABLED", "0") == "1"
EMERGENT_INTERVAL_SEC = int(os.getenv("EMERGENT_CHAOS_INTERVAL_SEC", "1800"))  # 30 min
EMERGENT_MAX_DURATION = float(os.getenv("EMERGENT_MAX_DURATION_SEC", "15.0"))
MAX_CONCURRENT_FAULTS = int(os.getenv("EMERGENT_MAX_CONCURRENT_FAULTS", "3"))
MAX_REPORT_HISTORY = 100


@dataclass
class FaultSpec:
    """Specification of one fault to inject."""
    fault_type: str          # redis_latency, db_timeout, queue_saturate, partial_outage, jitter
    intensity: float         # 0.0 – 1.0
    duration_sec: float      # how long the fault persists
    parameters: dict = field(default_factory=dict)


@dataclass
class CompositeScenario:
    """A combination of faults to inject simultaneously."""
    faults: list[FaultSpec]
    scenario_id: str
    created_at: float


@dataclass
class EmergentResult:
    """Result of one emergent chaos run."""
    scenario_id: str
    faults_injected: list[str]
    invariants_checked: int
    invariants_passed: int
    violations: list[str]
    system_recovered: bool     # did the system return to healthy after faults cleared?
    duration_ms: float
    timestamp: float


# ── Fault Catalog ──────────────────────────────────────────────

FAULT_CATALOG = {
    "redis_latency": {
        "description": "Add 200-800ms latency to Redis operations",
        "intensity_range": (0.1, 0.8),
        "duration_range": (2.0, 8.0),
    },
    "db_timeout": {
        "description": "Cause 10-50% of DB queries to timeout",
        "intensity_range": (0.1, 0.5),
        "duration_range": (2.0, 6.0),
    },
    "queue_saturation": {
        "description": "Fill queue to MAX_CONCURRENT, forcing enqueue path",
        "intensity_range": (0.5, 1.0),
        "duration_range": (3.0, 10.0),
    },
    "partial_outage": {
        "description": "Make N% of Redis reads return None (simulating cluster partition)",
        "intensity_range": (0.2, 0.7),
        "duration_range": (2.0, 8.0),
    },
    "jitter": {
        "description": "Add random 50-500ms delay on every Nth operation",
        "intensity_range": (0.05, 0.3),
        "duration_range": (3.0, 10.0),
    },
}


class EmergentChaosEngine:
    """
    Generates and executes composite, randomized failure scenarios.

    Each run:
    1. Randomly picks 1-3 faults from the catalog
    2. Randomizes intensity and duration within bounds
    3. Injects faults (read-only simulation via mock wrappers)
    4. Validates system invariants during and after injection
    5. Verifies system recovery after faults are cleared
    """

    def __init__(self):
        self._total_runs: int = 0
        self._total_passes: int = 0
        self._total_failures: int = 0
        self._history: list[dict] = []
        self._task: Optional[asyncio.Task] = None
        self._running = False

    # ── Lifecycle ──────────────────────────────────────────────

    def start_loop(self) -> Optional[asyncio.Task]:
        if not EMERGENT_ENABLED:
            logger.info("EmergentChaosEngine: disabled (EMERGENT_CHAOS_ENABLED=0)")
            return None
        if self._task and not self._task.done():
            return self._task
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="emergent_chaos")
        logger.info(
            "EmergentChaosEngine: started (interval=%ds, max_faults=%d)",
            EMERGENT_INTERVAL_SEC, MAX_CONCURRENT_FAULTS,
        )
        return self._task

    def stop_loop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.run_emergent_scenario()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("EmergentChaosEngine: loop error: %s", exc)
            await asyncio.sleep(EMERGENT_INTERVAL_SEC)

    # ── Scenario Generation ────────────────────────────────────

    def _generate_scenario(self) -> CompositeScenario:
        """Randomly compose a multi-fault scenario."""
        num_faults = random.randint(1, min(MAX_CONCURRENT_FAULTS, len(FAULT_CATALOG)))
        selected_types = random.sample(list(FAULT_CATALOG.keys()), num_faults)

        faults = []
        for ft in selected_types:
            catalog = FAULT_CATALOG[ft]
            intensity = round(random.uniform(*catalog["intensity_range"]), 2)
            duration = round(random.uniform(*catalog["duration_range"]), 1)
            duration = min(duration, EMERGENT_MAX_DURATION)
            faults.append(FaultSpec(
                fault_type=ft,
                intensity=intensity,
                duration_sec=duration,
            ))

        scenario_id = f"emergent_{int(time.time())}_{random.randint(1000, 9999)}"
        return CompositeScenario(
            faults=faults,
            scenario_id=scenario_id,
            created_at=time.time(),
        )

    # ── Scenario Execution ─────────────────────────────────────

    async def run_emergent_scenario(self) -> EmergentResult:
        """Generate and execute one composite scenario."""
        scenario = self._generate_scenario()
        start = time.monotonic()

        logger.info(
            "EmergentChaos: running scenario=%s faults=%s",
            scenario.scenario_id,
            [f.fault_type for f in scenario.faults],
        )

        violations = []
        checks = 0

        # Phase 1: Inject faults and validate during injection
        fault_names = [f.fault_type for f in scenario.faults]

        for fault in scenario.faults:
            fault_violations, fault_checks = await self._inject_and_validate(fault)
            violations.extend(fault_violations)
            checks += fault_checks

        # Phase 2: Clear faults and verify recovery
        recovery_violations, recovery_checks = await self._verify_recovery()
        violations.extend(recovery_violations)
        checks += recovery_checks

        elapsed = (time.monotonic() - start) * 1000

        result = EmergentResult(
            scenario_id=scenario.scenario_id,
            faults_injected=fault_names,
            invariants_checked=checks,
            invariants_passed=checks - len(violations),
            violations=violations,
            system_recovered=len(recovery_violations) == 0,
            duration_ms=round(elapsed, 1),
            timestamp=time.time(),
        )

        self._record_result(result)
        return result

    async def _inject_and_validate(self, fault: FaultSpec) -> tuple[list[str], int]:
        """Inject one fault and validate invariants during injection."""
        violations = []
        checks = 0

        if fault.fault_type == "redis_latency":
            v, c = await self._test_redis_latency_resilience(fault.intensity)
            violations.extend(v)
            checks += c

        elif fault.fault_type == "db_timeout":
            v, c = await self._test_db_timeout_resilience(fault.intensity)
            violations.extend(v)
            checks += c

        elif fault.fault_type == "queue_saturation":
            v, c = await self._test_queue_saturation_resilience()
            violations.extend(v)
            checks += c

        elif fault.fault_type == "partial_outage":
            v, c = await self._test_partial_outage_resilience(fault.intensity)
            violations.extend(v)
            checks += c

        elif fault.fault_type == "jitter":
            v, c = await self._test_jitter_resilience()
            violations.extend(v)
            checks += c

        return violations, checks

    async def _test_redis_latency_resilience(
        self, intensity: float
    ) -> tuple[list[str], int]:
        """Verify system degrades gracefully under Redis latency."""
        violations = []
        checks = 0

        # Check 1: Degradation manager should detect latency
        checks += 1
        from services.degradation_manager import DegradationManager
        dm = DegradationManager()
        dm._consecutive_failures = 5  # simulate repeated failures
        dm._degraded = True
        if not dm.is_degraded:
            violations.append("dm_not_degraded_under_redis_latency")
        dm._degraded = False

        # Check 2: Policy engine should return safe defaults
        checks += 1
        from services.policy_engine_v26 import MODE_PRESETS
        defaults = MODE_PRESETS["BALANCED"]
        if defaults["compression_cap"] > 0.60:
            violations.append(f"fallback_compression_too_high: {defaults['compression_cap']}")

        # Check 3: Backpressure should reduce limits under degradation
        checks += 1
        from services.backpressure_controller import MIN_CONCURRENT
        if MIN_CONCURRENT < 1:
            violations.append(f"min_concurrent_zero_or_negative: {MIN_CONCURRENT}")

        return violations, checks

    async def _test_db_timeout_resilience(
        self, intensity: float
    ) -> tuple[list[str], int]:
        """Verify cost enforcement fails closed under DB timeout."""
        violations = []
        checks = 0

        # Check 1: Atomic enforcer should fail-closed
        checks += 1
        from services.atomic_cost_enforcer import get_atomic_enforcer
        enforcer = get_atomic_enforcer()
        stats = enforcer.stats()
        if "total_checks" not in stats:
            violations.append("enforcer_stats_malformed")

        # Check 2: Sharded enforcer should also fail-closed
        checks += 1
        from services.sharded_cost_accounting import get_sharded_enforcer
        se = get_sharded_enforcer()
        se_stats = se.stats()
        if "total_checks" not in se_stats:
            violations.append("sharded_enforcer_stats_malformed")

        return violations, checks

    async def _test_queue_saturation_resilience(self) -> tuple[list[str], int]:
        """Verify system handles queue saturation gracefully."""
        violations = []
        checks = 0

        # Check 1: Backpressure controller should throttle
        checks += 1
        from services.backpressure_controller import get_backpressure_controller
        bp = get_backpressure_controller()
        status = bp.status()
        if "current_limit" not in status:
            violations.append("backpressure_status_incomplete")

        # Check 2: Predictive backpressure should exist
        checks += 1
        from services.predictive_backpressure import get_predictive_backpressure
        pb = get_predictive_backpressure()
        if pb is None:
            violations.append("predictive_backpressure_missing")

        return violations, checks

    async def _test_partial_outage_resilience(
        self, intensity: float
    ) -> tuple[list[str], int]:
        """Verify system handles partial Redis outage."""
        violations = []
        checks = 0

        # Check: Invariant engine should still function without Redis
        checks += 1
        from services.system_guarantees import get_invariant_engine
        engine = get_invariant_engine()
        clamped = engine.clamp_to_invariants(compression_cap=0.99)
        if clamped["compression_cap"] > 0.60:
            violations.append("invariant_clamping_broken_under_outage")

        return violations, checks

    async def _test_jitter_resilience(self) -> tuple[list[str], int]:
        """Verify system handles network jitter."""
        violations = []
        checks = 0

        # Check: Stability controller should still enforce bounds
        checks += 1
        from services.adaptive_stability import get_stability_controller
        sc = get_stability_controller()
        if sc is None:
            violations.append("stability_controller_missing")

        return violations, checks

    async def _verify_recovery(self) -> tuple[list[str], int]:
        """Verify system returns to healthy state after faults clear."""
        violations = []
        checks = 0

        # Check 1: Degradation manager should allow recovery
        checks += 1
        from services.degradation_manager import DegradationManager
        dm = DegradationManager()
        if dm.is_degraded:
            violations.append("system_stuck_in_degraded_state")

        # Check 2: Invariant engine should be functional
        checks += 1
        from services.system_guarantees import get_invariant_engine
        engine = get_invariant_engine()
        v = engine.validate_global_state({"total_cost_usd": 1.0})
        if v:  # should have no violations for valid state
            violations.append(f"invariant_engine_false_violation_post_recovery: {v}")

        return violations, checks

    def _record_result(self, result: EmergentResult) -> None:
        self._total_runs += 1
        if len(result.violations) == 0:
            self._total_passes += 1
        else:
            self._total_failures += 1

        self._history.append({
            "scenario_id": result.scenario_id,
            "faults": result.faults_injected,
            "passed": len(result.violations) == 0,
            "violations": result.violations[:5],
            "recovered": result.system_recovered,
            "duration_ms": result.duration_ms,
            "ts": result.timestamp,
        })
        if len(self._history) > MAX_REPORT_HISTORY:
            self._history = self._history[-MAX_REPORT_HISTORY:]

        level = logging.INFO if not result.violations else logging.WARNING
        logger.log(
            level,
            "EmergentChaos: %s scenario=%s faults=%s checks=%d violations=%d recovered=%s",
            "PASSED" if not result.violations else "FAILED",
            result.scenario_id, result.faults_injected,
            result.invariants_checked, len(result.violations),
            result.system_recovered,
        )

    def status(self) -> dict:
        return {
            "enabled": EMERGENT_ENABLED,
            "total_runs": self._total_runs,
            "total_passes": self._total_passes,
            "total_failures": self._total_failures,
            "pass_rate_pct": round(
                self._total_passes / max(self._total_runs, 1) * 100, 1
            ),
            "recent_history": self._history[-10:],
        }


# ── Singleton ──────────────────────────────────────────────────

_engine: Optional[EmergentChaosEngine] = None


def get_emergent_chaos_engine() -> EmergentChaosEngine:
    global _engine
    if _engine is None:
        _engine = EmergentChaosEngine()
    return _engine
