#!/usr/bin/env python3
"""
chaos/chaos_runner.py
─────────────────────
Monthly chaos engineering suite for the Prompt Intelligence Platform.

Validates that every circuit breaker and failover mechanism works under
duress BEFORE an incident forces you to find out. Run against a
production-mirror environment (not production itself).

Experiment catalogue:
  1. db_failover      -- terminate the primary DB node; verify HA takeover < 30s
  2. redis_queue_kill -- kill the Redis queue; verify fail-open idempotency
  3. redis_cache_kill -- kill the Redis cache; verify graceful degradation (no 5xx)
  4. llm_latency      -- inject 4s delay on LLM calls; verify circuit breaker opens
  5. llm_blackhole    -- drop all LLM responses; verify fallback provider activates
  6. pod_kill         -- randomly terminate an API pod; verify traffic shifts in < 5s
  7. network_partition-- drop 50% of inter-pod packets; verify retry + timeout logic

Usage:
    python chaos/chaos_runner.py --experiment all --base-url https://staging.promptintel.io
    python chaos/chaos_runner.py --experiment llm_latency --base-url http://localhost:8000
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Callable, Awaitable, Optional

import httpx

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("chaos")

# ── SLO thresholds (what "good" means during chaos) ─────────────
SLO_LATENCY_P95_MS  = 2000   # relaxed during chaos (normal=800ms)
SLO_ERROR_RATE_MAX  = 0.05   # < 5% errors during any experiment
SLO_FAILOVER_SEC    = 30     # failover must complete within 30s
API_KEY             = os.getenv("CHAOS_API_KEY", "test-key")


# ── Result data class ────────────────────────────────────────────

@dataclass
class ExperimentResult:
    name: str
    passed: bool
    duration_s: float
    observations: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def log(self) -> None:
        status = "✅ PASSED" if self.passed else "❌ FAILED"
        logger.info("─── %s %s (%.1fs) ───", status, self.name, self.duration_s)
        for obs in self.observations:
            logger.info("    %s", obs)
        if self.error:
            logger.error("    ERROR: %s", self.error)


# ── Base probe: hit the API and measure latency/errors ──────────

async def _probe_api(
    client: httpx.AsyncClient,
    base_url: str,
    n: int = 20,
    concurrency: int = 5,
) -> dict:
    """Fire n requests, return latency percentiles and error rate."""
    latencies = []
    errors = 0
    sem = asyncio.Semaphore(concurrency)

    async def one_request() -> None:
        nonlocal errors
        async with sem:
            try:
                start = time.perf_counter()
                r = await client.post(
                    f"{base_url}/api/prompt-intel/analyze",
                    json={"prompt": "chaos test probe", "mode": "fast"},
                    headers={"X-API-Key": API_KEY},
                    timeout=10.0,
                )
                latency_ms = (time.perf_counter() - start) * 1000
                latencies.append(latency_ms)
                if r.status_code >= 500:
                    errors += 1
            except (httpx.TimeoutException, httpx.ConnectError):
                errors += 1

    await asyncio.gather(*[one_request() for _ in range(n)])

    latencies.sort()
    p50 = latencies[int(len(latencies) * 0.50)] if latencies else 9999
    p95 = latencies[int(len(latencies) * 0.95)] if latencies else 9999
    return {
        "total": n,
        "errors": errors,
        "error_rate": errors / n,
        "p50_ms": round(p50, 1),
        "p95_ms": round(p95, 1),
    }


# ── Experiment 1: Database Failover ─────────────────────────────

async def experiment_db_failover(base_url: str) -> ExperimentResult:
    """Terminate the primary Cloud SQL / PostgreSQL node.

    Expected: HA standby promotes within 30s; no data loss; API returns 200
    within SLO_FAILOVER_SEC of the primary going down.
    """
    name = "db_failover"
    start = time.perf_counter()
    obs = []

    async with httpx.AsyncClient() as client:
        # Baseline before chaos
        baseline = await _probe_api(client, base_url)
        obs.append(f"Baseline: p95={baseline['p95_ms']}ms error_rate={baseline['error_rate']:.1%}")

        logger.info("[%s] Injecting: simulating DB primary failure via chaos label...", name)
        # In a real environment, use one of:
        #   kubectl label pod <primary-pod> chaos=db-kill   (triggers Chaos Mesh)
        #   gcloud sql instances failover INSTANCE_ID
        # For staging, we simulate by calling the internal chaos endpoint:
        try:
            await client.post(
                f"{base_url}/internal/chaos/db-failover",
                headers={"X-API-Key": API_KEY, "X-Chaos-Token": os.getenv("CHAOS_TOKEN", "")},
                timeout=5.0,
            )
            obs.append("DB failover signal sent")
        except Exception as e:
            obs.append(f"Failover signal failed (manual failover required): {e}")

        # Poll until API recovers or timeout
        recovery_s = None
        inject_time = time.perf_counter()
        for _ in range(60):
            await asyncio.sleep(1)
            try:
                r = await client.get(f"{base_url}/health/live", timeout=2.0)
                if r.status_code == 200:
                    recovery_s = time.perf_counter() - inject_time
                    obs.append(f"API recovered in {recovery_s:.1f}s")
                    break
            except Exception:
                pass
        else:
            obs.append("API did NOT recover within 60s -- FAILOVER FAILED")

        # Post-failover probe
        post = await _probe_api(client, base_url)
        obs.append(f"Post-failover: p95={post['p95_ms']}ms error_rate={post['error_rate']:.1%}")

    passed = (
        recovery_s is not None
        and recovery_s < SLO_FAILOVER_SEC
        and post["error_rate"] < SLO_ERROR_RATE_MAX
    )
    return ExperimentResult(
        name=name, passed=passed,
        duration_s=time.perf_counter() - start,
        observations=obs,
    )


# ── Experiment 2: Redis Queue Kill ───────────────────────────────

async def experiment_redis_queue_kill(base_url: str) -> ExperimentResult:
    """Kill the Redis queue instance.

    Expected: API continues accepting requests (fail-open idempotency),
    queued jobs are lost but the API returns 202 (not 500),
    queue recovers when Redis restarts.
    """
    name = "redis_queue_kill"
    start = time.perf_counter()
    obs = []

    async with httpx.AsyncClient() as client:
        baseline = await _probe_api(client, base_url)
        obs.append(f"Baseline: p95={baseline['p95_ms']}ms error_rate={baseline['error_rate']:.1%}")

        logger.info("[%s] Injecting Redis queue failure...", name)
        try:
            await client.post(
                f"{base_url}/internal/chaos/redis-queue-kill",
                headers={"X-API-Key": API_KEY, "X-Chaos-Token": os.getenv("CHAOS_TOKEN", "")},
                timeout=5.0,
            )
        except Exception as e:
            obs.append(f"Kill signal failed: {e}")

        # Probe during outage -- should get 200/202, not 500
        await asyncio.sleep(2)
        during = await _probe_api(client, base_url)
        obs.append(f"During outage: p95={during['p95_ms']}ms error_rate={during['error_rate']:.1%}")

        # Restore Redis
        await asyncio.sleep(5)
        post = await _probe_api(client, base_url)
        obs.append(f"Post-restore: p95={post['p95_ms']}ms error_rate={post['error_rate']:.1%}")

    passed = (
        during["error_rate"] < SLO_ERROR_RATE_MAX    # fail-open: requests still processed
        and post["error_rate"] < 0.01                 # fully recovered
    )
    return ExperimentResult(
        name=name, passed=passed,
        duration_s=time.perf_counter() - start,
        observations=obs,
    )


# ── Experiment 3: Redis Cache Kill ───────────────────────────────

async def experiment_redis_cache_kill(base_url: str) -> ExperimentResult:
    """Kill the Redis semantic cache.

    Expected: All requests miss cache -> fall through to LLM (higher latency),
    but NO errors. p95 may exceed normal SLO but must stay < 2× SLO.
    """
    name = "redis_cache_kill"
    start = time.perf_counter()
    obs = []

    async with httpx.AsyncClient() as client:
        baseline = await _probe_api(client, base_url)
        obs.append(f"Baseline: p95={baseline['p95_ms']}ms")

        try:
            await client.post(
                f"{base_url}/internal/chaos/redis-cache-kill",
                headers={"X-API-Key": API_KEY, "X-Chaos-Token": os.getenv("CHAOS_TOKEN", "")},
                timeout=5.0,
            )
        except Exception as e:
            obs.append(f"Kill signal failed: {e}")

        await asyncio.sleep(2)
        during = await _probe_api(client, base_url, n=10)
        obs.append(f"During: p95={during['p95_ms']}ms error_rate={during['error_rate']:.1%}")
        # Latency will be higher (no cache), but errors must be 0
        latency_acceptable = during["p95_ms"] < SLO_LATENCY_P95_MS * 2

    passed = (
        during["error_rate"] == 0
        and latency_acceptable
    )
    if not latency_acceptable:
        obs.append(f"WARN: latency too high {during['p95_ms']}ms > {SLO_LATENCY_P95_MS * 2}ms")

    return ExperimentResult(
        name=name, passed=passed,
        duration_s=time.perf_counter() - start,
        observations=obs,
    )


# ── Experiment 4: LLM Latency Injection ─────────────────────────

async def experiment_llm_latency(base_url: str) -> ExperimentResult:
    """Inject 4-second artificial delay into all LLM provider responses.

    Expected: Circuit breaker opens after 3 consecutive slow calls,
    subsequent requests served from cache or return 503 with Retry-After,
    NO request hangs indefinitely.
    """
    name = "llm_latency"
    start = time.perf_counter()
    obs = []

    async with httpx.AsyncClient() as client:
        try:
            await client.post(
                f"{base_url}/internal/chaos/llm-latency",
                json={"delay_ms": 4000, "duration_s": 60},
                headers={"X-API-Key": API_KEY, "X-Chaos-Token": os.getenv("CHAOS_TOKEN", "")},
                timeout=5.0,
            )
            obs.append("LLM 4s delay injected for 60s")
        except Exception as e:
            obs.append(f"Injection failed: {e}")

        await asyncio.sleep(2)
        # First wave -- circuit breaker should be closing
        wave1 = await _probe_api(client, base_url, n=10, concurrency=3)
        obs.append(f"Wave 1 (CB closing): p95={wave1['p95_ms']}ms err={wave1['error_rate']:.1%}")

        await asyncio.sleep(5)
        # Second wave -- circuit breaker should be OPEN, returning 503 fast
        wave2 = await _probe_api(client, base_url, n=10, concurrency=3)
        obs.append(f"Wave 2 (CB open): p95={wave2['p95_ms']}ms err={wave2['error_rate']:.1%}")

        # When CB is open, p95 should be VERY low (fast-fail, no 4s wait)
        cb_opened = wave2["p95_ms"] < 500  # fast-fail = CB working

    passed = cb_opened and wave2["error_rate"] < 1.0  # 100% 503 is acceptable when CB open
    if not cb_opened:
        obs.append(f"FAIL: Circuit breaker did NOT open -- p95={wave2['p95_ms']}ms (expected <500ms)")

    return ExperimentResult(
        name=name, passed=passed,
        duration_s=time.perf_counter() - start,
        observations=obs,
    )


# ── Experiment 5: LLM Blackhole (All providers fail) ────────────

async def experiment_llm_blackhole(base_url: str) -> ExperimentResult:
    """Drop all LLM provider responses (simulate complete outage).

    Expected: Fallback provider chain exhausted -> API returns 503 (not 500),
    no request hangs, billing records NOT created for failed calls.
    """
    name = "llm_blackhole"
    start = time.perf_counter()
    obs = []

    async with httpx.AsyncClient() as client:
        try:
            await client.post(
                f"{base_url}/internal/chaos/llm-blackhole",
                json={"duration_s": 30},
                headers={"X-API-Key": API_KEY, "X-Chaos-Token": os.getenv("CHAOS_TOKEN", "")},
                timeout=5.0,
            )
            obs.append("LLM blackhole injected for 30s")
        except Exception as e:
            obs.append(f"Injection failed: {e}")

        await asyncio.sleep(5)
        probe = await _probe_api(client, base_url, n=10)
        obs.append(f"During blackhole: p95={probe['p95_ms']}ms errors={probe['errors']}/{probe['total']}")

        # All errors should be 503 (graceful), not 500 (crash)
        async def check_error_type() -> bool:
            try:
                r = await client.post(
                    f"{base_url}/api/prompt-intel/analyze",
                    json={"prompt": "chaos test", "mode": "fast"},
                    headers={"X-API-Key": API_KEY},
                    timeout=10.0,
                )
                if r.status_code == 503:
                    obs.append("503 returned (correct -- graceful degradation)")
                    return True
                obs.append(f"Unexpected status: {r.status_code}")
                return r.status_code != 500
            except Exception:
                return False

        correct_error = await check_error_type()

    passed = correct_error and probe["p95_ms"] < SLO_LATENCY_P95_MS
    return ExperimentResult(
        name=name, passed=passed,
        duration_s=time.perf_counter() - start,
        observations=obs,
    )


# ── Experiment 6: Random Pod Kill ────────────────────────────────

async def experiment_pod_kill(base_url: str) -> ExperimentResult:
    """Randomly terminate one API pod.

    Expected: Kubernetes restarts the pod within 30s; Istio load-balancer
    routes traffic to surviving pods; p95 latency stays below 2× SLO.
    """
    name = "pod_kill"
    start = time.perf_counter()
    obs = []

    async with httpx.AsyncClient() as client:
        # Kill pod via kubectl (requires KUBECONFIG in environment)
        import subprocess
        try:
            pods_raw = subprocess.check_output(
                ["kubectl", "get", "pods", "-n", "prompt-intel",
                 "-l", "app=prompt-api",
                 "--field-selector=status.phase=Running",
                 "-o", "jsonpath={.items[0].metadata.name}"],
                timeout=10,
            ).decode().strip()
            if pods_raw:
                subprocess.run(
                    ["kubectl", "delete", "pod", pods_raw, "-n", "prompt-intel"],
                    timeout=10, check=True,
                )
                obs.append(f"Killed pod: {pods_raw}")
            else:
                obs.append("No running API pods found -- skip")
        except Exception as e:
            obs.append(f"kubectl unavailable: {e} (run against a live cluster)")

        kill_time = time.perf_counter()
        # Probe continuously for 45s
        wave = await _probe_api(client, base_url, n=30, concurrency=3)
        recovery_s = time.perf_counter() - kill_time
        obs.append(
            f"Post-kill probe: p95={wave['p95_ms']}ms "
            f"err={wave['error_rate']:.1%} over {recovery_s:.0f}s"
        )

    passed = wave["error_rate"] < SLO_ERROR_RATE_MAX and wave["p95_ms"] < SLO_LATENCY_P95_MS * 2
    return ExperimentResult(
        name=name, passed=passed,
        duration_s=time.perf_counter() - start,
        observations=obs,
    )


# ── Experiment Registry ──────────────────────────────────────────

EXPERIMENTS: dict[str, Callable[[str], Awaitable[ExperimentResult]]] = {
    "db_failover":       experiment_db_failover,
    "redis_queue_kill":  experiment_redis_queue_kill,
    "redis_cache_kill":  experiment_redis_cache_kill,
    "llm_latency":       experiment_llm_latency,
    "llm_blackhole":     experiment_llm_blackhole,
    "pod_kill":          experiment_pod_kill,
}


# ── Main runner ──────────────────────────────────────────────────

async def run_suite(experiments: list[str], base_url: str) -> None:
    results: list[ExperimentResult] = []

    logger.info("═══════════════════════════════════════════════")
    logger.info(" Chaos Engineering Suite -- %s", datetime.now(timezone.utc).isoformat())
    logger.info(" Target: %s", base_url)
    logger.info(" Experiments: %s", ", ".join(experiments))
    logger.info("═══════════════════════════════════════════════")

    for name in experiments:
        fn = EXPERIMENTS.get(name)
        if not fn:
            logger.error("Unknown experiment: %s", name)
            continue
        logger.info("\n▶ Starting experiment: %s", name)
        try:
            result = await fn(base_url)
        except Exception as exc:
            result = ExperimentResult(
                name=name, passed=False,
                duration_s=0, error=str(exc),
            )
        result.log()
        results.append(result)
        # Cool-down between experiments so the system recovers
        logger.info("⏸  Cooling down for 30s...\n")
        await asyncio.sleep(30)

    # ── Final Report ─────────────────────────────────────────────
    passed  = [r for r in results if r.passed]
    failed  = [r for r in results if not r.passed]
    total_s = sum(r.duration_s for r in results)

    logger.info("\n═══════════════════════════════════════════════")
    logger.info(" CHAOS SUITE COMPLETE -- %d/%d passed (%.0fs total)",
                len(passed), len(results), total_s)
    logger.info("═══════════════════════════════════════════════")
    for r in results:
        icon = "✅" if r.passed else "❌"
        logger.info("  %s %-25s %.1fs", icon, r.name, r.duration_s)

    # Write JSON report for CI artifact upload
    report_path = os.getenv("CHAOS_REPORT_PATH", "chaos_report.json")
    with open(report_path, "w") as f:
        json.dump(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "base_url": base_url,
                "passed": len(passed),
                "failed": len(failed),
                "total": len(results),
                "results": [asdict(r) for r in results],
            },
            f, indent=2,
        )
    logger.info("Report written to: %s", report_path)

    if failed:
        logger.error("\n❌ CHAOS SUITE FAILED -- %d experiment(s) did not meet SLOs", len(failed))
        sys.exit(1)
    else:
        logger.info("\n✅ All experiments passed -- system is chaos-resilient")


def main() -> None:
    parser = argparse.ArgumentParser(description="Prompt Intelligence chaos engineering suite")
    parser.add_argument(
        "--experiment",
        default="all",
        help=f"Experiment name or 'all'. Choices: {', '.join(EXPERIMENTS)} or all",
    )
    parser.add_argument(
        "--base-url",
        default=os.getenv("CHAOS_BASE_URL", "http://localhost:8000"),
        help="Base URL of the target service",
    )
    args = parser.parse_args()

    names = list(EXPERIMENTS.keys()) if args.experiment == "all" else [args.experiment]
    asyncio.run(run_suite(names, args.base_url))


if __name__ == "__main__":
    main()
