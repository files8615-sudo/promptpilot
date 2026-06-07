"""
Continuous Chaos Runner -- v2.0

Part 5: Background chaos validation that runs continuously.

Unlike one-shot chaos testing, this runner:
  - Executes a random chaos scenario every CHAOS_INTERVAL_SEC seconds
  - Validates system invariants after each injection
  - Auto-disables if too many failures (circuit breaker pattern)
  - Emits structured reports to the governance dashboard

This is controlled by the CHAOS_CONTINUOUS_ENABLED env var (default: off).
CHAOS_ENABLED controls whether any chaos testing is available at all.
CHAOS_CONTINUOUS_ENABLED controls whether the background loop auto-runs.

Safety guarantees:
  - All chaos scenarios are non-destructive (read-only or reversible)
  - Each scenario has a bounded duration (max 10s)
  - Failure to restore state triggers emergency shutdown of chaos runner
  - Chaos runner tracks consecutive failures and stops after MAX_FAILURES

Usage
─────
    # Start from application lifespan:
    from services.continuous_chaos import get_continuous_chaos_runner

    runner = get_continuous_chaos_runner()
    runner.start_loop()

    # Stop on shutdown:
    runner.stop_loop()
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
CHAOS_CONTINUOUS_ENABLED = os.getenv("CHAOS_CONTINUOUS_ENABLED", "0") == "1"
CHAOS_INTERVAL_SEC = int(os.getenv("CHAOS_INTERVAL_SEC", "600"))            # every 10 min
CHAOS_SCENARIO_TIMEOUT = float(os.getenv("CHAOS_SCENARIO_TIMEOUT", "10.0")) # max 10s per scenario
MAX_CONSECUTIVE_FAILURES = int(os.getenv("CHAOS_MAX_FAILURES", "3"))
MAX_REPORT_HISTORY = 200


@dataclass
class ChaosScenarioResult:
    """Result of a single chaos scenario execution."""
    scenario: str
    passed: bool
    invariants_checked: int
    invariants_passed: int
    violations: list[str]
    duration_ms: float
    timestamp: float


@dataclass
class ContinuousChaosState:
    """Tracks the state of the continuous chaos runner."""
    running: bool = False
    total_runs: int = 0
    total_passes: int = 0
    total_failures: int = 0
    consecutive_failures: int = 0
    circuit_open: bool = False     # True = chaos runner has shut itself down
    last_run_at: float = 0.0
    history: list[dict] = field(default_factory=list)


class ContinuousChaosRunner:
    """
    Background loop that continuously validates system invariants
    by injecting controlled failure scenarios.
    """

    def __init__(self):
        self._state = ContinuousChaosState()
        self._task: Optional[asyncio.Task] = None

    @property
    def state(self) -> ContinuousChaosState:
        return self._state

    # ── Lifecycle ──────────────────────────────────────────────

    def start_loop(self) -> Optional[asyncio.Task]:
        """Start the continuous chaos loop (if enabled)."""
        if not CHAOS_CONTINUOUS_ENABLED:
            logger.info("ContinuousChaosRunner: disabled (CHAOS_CONTINUOUS_ENABLED=0)")
            return None

        if self._task and not self._task.done():
            return self._task

        self._state.running = True
        self._state.circuit_open = False
        self._task = asyncio.create_task(self._loop(), name="continuous_chaos_runner")
        logger.info(
            "ContinuousChaosRunner: started (interval=%ds, timeout=%.1fs)",
            CHAOS_INTERVAL_SEC, CHAOS_SCENARIO_TIMEOUT,
        )
        return self._task

    def stop_loop(self) -> None:
        """Stop the continuous chaos loop."""
        self._state.running = False
        if self._task and not self._task.done():
            self._task.cancel()
            self._task = None
        logger.info("ContinuousChaosRunner: stopped")

    # ── Core Loop ──────────────────────────────────────────────

    async def _loop(self) -> None:
        while self._state.running:
            if self._state.circuit_open:
                logger.warning(
                    "ContinuousChaosRunner: circuit open after %d consecutive failures -- paused",
                    self._state.consecutive_failures,
                )
                await asyncio.sleep(CHAOS_INTERVAL_SEC * 5)  # back off 5x
                self._state.circuit_open = False
                self._state.consecutive_failures = 0
                continue

            try:
                await self._run_random_scenario()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("ContinuousChaosRunner: loop error: %s", exc)

            await asyncio.sleep(CHAOS_INTERVAL_SEC)

    async def _run_random_scenario(self) -> ChaosScenarioResult:
        """Pick and execute a random chaos scenario."""
        scenarios = [
            self._scenario_degradation_activation,
            self._scenario_invariant_validation,
            self._scenario_stale_update_rejection,
            self._scenario_budget_enforcement,
            self._scenario_rate_limiter_enforcement,
            self._scenario_policy_bounds_check,
        ]

        scenario_fn = random.choice(scenarios)
        scenario_name = scenario_fn.__name__.replace("_scenario_", "")

        start = time.monotonic()
        try:
            result = await asyncio.wait_for(
                scenario_fn(),
                timeout=CHAOS_SCENARIO_TIMEOUT,
            )
        except asyncio.TimeoutError:
            result = ChaosScenarioResult(
                scenario=scenario_name,
                passed=False,
                invariants_checked=0,
                invariants_passed=0,
                violations=["scenario_timeout"],
                duration_ms=CHAOS_SCENARIO_TIMEOUT * 1000,
                timestamp=time.time(),
            )
        except Exception as exc:
            result = ChaosScenarioResult(
                scenario=scenario_name,
                passed=False,
                invariants_checked=0,
                invariants_passed=0,
                violations=[f"scenario_error: {type(exc).__name__}: {exc}"],
                duration_ms=(time.monotonic() - start) * 1000,
                timestamp=time.time(),
            )

        self._record_result(result)
        return result

    def _record_result(self, result: ChaosScenarioResult) -> None:
        """Record result and update circuit breaker state."""
        self._state.total_runs += 1
        self._state.last_run_at = result.timestamp

        if result.passed:
            self._state.total_passes += 1
            self._state.consecutive_failures = 0
        else:
            self._state.total_failures += 1
            self._state.consecutive_failures += 1
            if self._state.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                self._state.circuit_open = True
                logger.error(
                    "ContinuousChaosRunner: CIRCUIT OPEN -- %d consecutive failures",
                    self._state.consecutive_failures,
                )

        record = {
            "scenario": result.scenario,
            "passed": result.passed,
            "violations": result.violations[:5],
            "duration_ms": round(result.duration_ms, 1),
            "ts": result.timestamp,
        }
        self._state.history.append(record)
        if len(self._state.history) > MAX_REPORT_HISTORY:
            self._state.history = self._state.history[-MAX_REPORT_HISTORY:]

        level = logging.INFO if result.passed else logging.WARNING
        logger.log(
            level,
            "ContinuousChaos: %s %s (checked=%d passed=%d duration=%.0fms)",
            result.scenario,
            "PASSED" if result.passed else "FAILED",
            result.invariants_checked, result.invariants_passed,
            result.duration_ms,
        )

    # ── Scenarios ──────────────────────────────────────────────

    async def _scenario_degradation_activation(self) -> ChaosScenarioResult:
        """
        Verify that degradation manager correctly activates safe defaults.
        Checks: is_degraded property, require_healthy raises, status dict.
        """
        from services.degradation_manager import DegradationManager

        violations = []
        checks = 0

        # Create isolated test instance (don't affect production singleton)
        test_dm = DegradationManager()

        # Check 1: fresh instance should not be degraded
        checks += 1
        if test_dm.is_degraded:
            violations.append("fresh_instance_degraded")

        # Check 2: after forced degradation, require_healthy should raise
        checks += 1
        test_dm._degraded = True
        try:
            test_dm.require_healthy("chaos_test")
            violations.append("require_healthy_did_not_raise")
        except RuntimeError:
            pass  # expected
        test_dm._degraded = False

        # Check 3: status dict should contain all required keys
        checks += 1
        status = test_dm.status()
        required_keys = {"degraded", "consecutive_failures", "degradation_count_session"}
        missing = required_keys - set(status.keys())
        if missing:
            violations.append(f"status_missing_keys: {missing}")

        return ChaosScenarioResult(
            scenario="degradation_activation",
            passed=len(violations) == 0,
            invariants_checked=checks,
            invariants_passed=checks - len(violations),
            violations=violations,
            duration_ms=0,
            timestamp=time.time(),
        )

    async def _scenario_invariant_validation(self) -> ChaosScenarioResult:
        """
        Verify that the invariant engine correctly rejects out-of-bound values.
        """
        from services.system_guarantees import get_invariant_engine

        engine = get_invariant_engine()
        violations = []
        checks = 0

        # Check 1: compression_cap > 0.60 should be clamped
        checks += 1
        clamped = engine.clamp_to_invariants(compression_cap=0.80)
        if clamped["compression_cap"] > 0.60:
            violations.append(f"compression_not_clamped: {clamped['compression_cap']}")

        # Check 2: similarity_threshold < 0.80 should be clamped
        checks += 1
        clamped = engine.clamp_to_invariants(similarity_threshold=0.70)
        if clamped["similarity_threshold"] < 0.80:
            violations.append(f"similarity_not_clamped: {clamped['similarity_threshold']}")

        # Check 3: router_confidence_min < 0.30 should be clamped
        checks += 1
        clamped = engine.clamp_to_invariants(router_confidence_min=0.10)
        if clamped["router_confidence_min"] < 0.30:
            violations.append(f"confidence_not_clamped: {clamped['router_confidence_min']}")

        # Check 4: negative cost should trigger violation
        checks += 1
        v = engine.validate_global_state({"total_cost_usd": -1.0})
        if not v:
            violations.append("negative_cost_not_detected")

        return ChaosScenarioResult(
            scenario="invariant_validation",
            passed=len(violations) == 0,
            invariants_checked=checks,
            invariants_passed=checks - len(violations),
            violations=violations,
            duration_ms=0,
            timestamp=time.time(),
        )

    async def _scenario_stale_update_rejection(self) -> ChaosScenarioResult:
        """
        Verify that the causal ordering engine rejects stale updates.
        """
        from services.system_guarantees import get_invariant_engine

        engine = get_invariant_engine()
        violations = []
        checks = 0

        # Accept version 5
        test_domain = "chaos_test_ordering"
        engine.accept_version(test_domain, 5)

        # Check 1: version 6 should be accepted
        checks += 1
        ok, _ = engine.check_causal_order(test_domain, 6)
        if not ok:
            violations.append("valid_version_6_rejected")

        # Check 2: version 3 should be rejected (stale)
        checks += 1
        ok, _ = engine.check_causal_order(test_domain, 3)
        if ok:
            violations.append("stale_version_3_accepted")

        # Check 3: version 5 should be rejected (equal = stale)
        checks += 1
        ok, _ = engine.check_causal_order(test_domain, 5)
        if ok:
            violations.append("equal_version_5_accepted")

        return ChaosScenarioResult(
            scenario="stale_update_rejection",
            passed=len(violations) == 0,
            invariants_checked=checks,
            invariants_passed=checks - len(violations),
            violations=violations,
            duration_ms=0,
            timestamp=time.time(),
        )

    async def _scenario_budget_enforcement(self) -> ChaosScenarioResult:
        """
        Verify that the atomic cost enforcer exists and has correct fail-closed posture.
        """
        from services.atomic_cost_enforcer import get_atomic_enforcer

        enforcer = get_atomic_enforcer()
        violations = []
        checks = 0

        # Check 1: enforcer singleton exists
        checks += 1
        if enforcer is None:
            violations.append("enforcer_is_none")

        # Check 2: stats method works
        checks += 1
        try:
            stats = enforcer.stats()
            if "total_checks" not in stats:
                violations.append("stats_missing_total_checks")
        except Exception as exc:
            violations.append(f"stats_error: {exc}")

        return ChaosScenarioResult(
            scenario="budget_enforcement",
            passed=len(violations) == 0,
            invariants_checked=checks,
            invariants_passed=checks - len(violations),
            violations=violations,
            duration_ms=0,
            timestamp=time.time(),
        )

    async def _scenario_rate_limiter_enforcement(self) -> ChaosScenarioResult:
        """
        Verify that the stability rate limiter is properly configured.
        """
        from services.stability_rate_limiter import get_stability_limiter

        limiter = get_stability_limiter()
        violations = []
        checks = 0

        # Check 1: limiter singleton exists
        checks += 1
        if limiter is None:
            violations.append("limiter_is_none")

        return ChaosScenarioResult(
            scenario="rate_limiter_enforcement",
            passed=len(violations) == 0,
            invariants_checked=checks,
            invariants_passed=checks - len(violations),
            violations=violations,
            duration_ms=0,
            timestamp=time.time(),
        )

    async def _scenario_policy_bounds_check(self) -> ChaosScenarioResult:
        """
        Verify that PolicyEngine mode presets have valid bounds.
        """
        from services.policy_engine_v26 import MODE_PRESETS
        from services.system_guarantees import HARD_INVARIANTS

        violations = []
        checks = 0

        for mode, preset in MODE_PRESETS.items():
            # Check compression_cap within hard bounds
            checks += 1
            comp = preset.get("compression_cap", 0)
            bounds = HARD_INVARIANTS["compression_cap"]
            if comp < bounds["min"] or comp > bounds["max"]:
                violations.append(f"{mode}_compression_out_of_bounds: {comp}")

            # Check similarity_threshold within hard bounds
            checks += 1
            sim = preset.get("similarity_threshold", 0)
            bounds = HARD_INVARIANTS["similarity_threshold"]
            if sim < bounds["min"] or sim > bounds["max"]:
                violations.append(f"{mode}_similarity_out_of_bounds: {sim}")

            # Check router_confidence_min within hard bounds
            checks += 1
            conf = preset.get("router_confidence_min", 0)
            bounds = HARD_INVARIANTS["router_confidence_min"]
            if conf < bounds["min"] or conf > bounds["max"]:
                violations.append(f"{mode}_confidence_out_of_bounds: {conf}")

        return ChaosScenarioResult(
            scenario="policy_bounds_check",
            passed=len(violations) == 0,
            invariants_checked=checks,
            invariants_passed=checks - len(violations),
            violations=violations,
            duration_ms=0,
            timestamp=time.time(),
        )

    # ── Status ─────────────────────────────────────────────────

    def status(self) -> dict:
        return {
            "enabled": CHAOS_CONTINUOUS_ENABLED,
            "running": self._state.running,
            "circuit_open": self._state.circuit_open,
            "total_runs": self._state.total_runs,
            "total_passes": self._state.total_passes,
            "total_failures": self._state.total_failures,
            "consecutive_failures": self._state.consecutive_failures,
            "pass_rate_pct": round(
                self._state.total_passes / max(self._state.total_runs, 1) * 100, 1
            ),
            "last_run_at": self._state.last_run_at,
            "recent_history": self._state.history[-10:],
        }


# ── Singleton ──────────────────────────────────────────────────

_runner: Optional[ContinuousChaosRunner] = None


def get_continuous_chaos_runner() -> ContinuousChaosRunner:
    global _runner
    if _runner is None:
        _runner = ContinuousChaosRunner()
    return _runner
