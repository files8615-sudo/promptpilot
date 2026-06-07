#!/usr/bin/env python3
"""
scripts/canary_rollback_controller.py
──────────────────────────────────────
Autonomous canary promotion + rollback controller.

Called by the CI/CD pipeline at each canary stage. Queries Prometheus
for the error rate of canary pods over the observation window. If the
error rate exceeds the threshold, it executes an immediate rollback and
exits non-zero to fail the pipeline.

Promotion stages:
  Stage 1:  5% canary, 95% stable  -- observe 5 min
  Stage 2: 25% canary, 75% stable  -- observe 10 min
  Stage 3: 50% canary, 50% stable  -- observe 10 min
  Stage 4: 100% canary -> canary becomes new stable (promote)

Rollback trigger:
  canary error rate > 1% over the observation window
  OR canary p99 latency > 2× stable p99 latency

Usage (called by canary-deploy.yml):
    python scripts/canary_rollback_controller.py \\
        --stage 1 \\
        --canary-tag sha-abc12345 \\
        --namespace prompt-intel \\
        --prometheus-url http://prometheus.monitoring.svc:9090 \\
        --observation-minutes 5
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Optional

import httpx

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("canary-controller")

# ── Thresholds ────────────────────────────────────────────────────
ERROR_RATE_THRESHOLD  = float(os.getenv("CANARY_ERROR_RATE_MAX", "0.01"))   # 1%
LATENCY_RATIO_MAX     = float(os.getenv("CANARY_LATENCY_RATIO_MAX", "2.0")) # 2× stable
POLL_INTERVAL_SECONDS = int(os.getenv("CANARY_POLL_INTERVAL", "30"))

# Stage -> (canary_weight, stable_weight, min_observations)
STAGES = {
    1: (5,   95,  3),   # 5%  -- 3 clean polls = pass
    2: (25,  75,  5),   # 25% -- 5 clean polls
    3: (50,  50,  8),   # 50% -- 8 clean polls
    4: (100,  0, 10),   # 100% -- 10 clean polls before full promote
}


# ── Prometheus query helpers ─────────────────────────────────────

def _query(prom_url: str, promql: str) -> Optional[float]:
    """Execute an instant PromQL query, return scalar result or None."""
    try:
        r = httpx.get(
            f"{prom_url}/api/v1/query",
            params={"query": promql},
            timeout=10.0,
        )
        r.raise_for_status()
        result = r.json().get("data", {}).get("result", [])
        if result:
            return float(result[0]["value"][1])
    except Exception as exc:
        logger.warning("Prometheus query failed: %s", exc)
    return None


def get_canary_error_rate(prom_url: str, window: str = "5m") -> Optional[float]:
    """Return the error rate (0.0–1.0) for canary pods."""
    return _query(
        prom_url,
        f"""
        sum(rate(http_requests_total{{
            track="canary",
            outcome!="success"
        }}[{window}]))
        /
        sum(rate(http_requests_total{{
            track="canary"
        }}[{window}]))
        """
    )


def get_stable_error_rate(prom_url: str, window: str = "5m") -> Optional[float]:
    return _query(
        prom_url,
        f"""
        sum(rate(http_requests_total{{
            track="stable",
            outcome!="success"
        }}[{window}]))
        /
        sum(rate(http_requests_total{{
            track="stable"
        }}[{window}]))
        """
    )


def get_canary_p99_latency(prom_url: str, window: str = "5m") -> Optional[float]:
    return _query(
        prom_url,
        f"""
        histogram_quantile(0.99,
          sum(rate(request_duration_seconds_bucket{{track="canary"}}[{window}]))
          by (le)
        )
        """
    )


def get_stable_p99_latency(prom_url: str, window: str = "5m") -> Optional[float]:
    return _query(
        prom_url,
        f"""
        histogram_quantile(0.99,
          sum(rate(request_duration_seconds_bucket{{track="stable"}}[{window}]))
          by (le)
        )
        """
    )


# ── Kubectl helpers ───────────────────────────────────────────────

def _kubectl(args: list[str], check: bool = True) -> str:
    result = subprocess.run(
        ["kubectl"] + args,
        capture_output=True, text=True, check=check,
    )
    if result.returncode != 0:
        logger.error("kubectl %s failed:\n%s", " ".join(args), result.stderr)
    return result.stdout.strip()


def set_canary_weights(
    namespace: str,
    canary_weight: int,
    stable_weight: int,
) -> None:
    """Patch the Istio VirtualService to set the new traffic split."""
    logger.info(
        "Setting traffic split -> canary=%d%% stable=%d%%",
        canary_weight, stable_weight,
    )
    patch = {
        "spec": {
            "http": [
                # First rule: x-canary header -> always 100% canary
                {
                    "match": [{"headers": {"x-canary": {"exact": "true"}}}],
                    "route": [{"destination": {"host": "prompt-api-canary",
                                               "port": {"number": 8000}},
                               "weight": 100}]
                },
                # Second rule: normal traffic split
                {
                    "route": [
                        {"destination": {"host": "prompt-api-stable",
                                         "port": {"number": 8000}},
                         "weight": stable_weight},
                        {"destination": {"host": "prompt-api-canary",
                                         "port": {"number": 8000}},
                         "weight": canary_weight},
                    ]
                }
            ]
        },
        "metadata": {
            "annotations": {
                "canary.prompt-intel/canary-weight": str(canary_weight),
                "canary.prompt-intel/stable-weight": str(stable_weight),
            }
        }
    }
    _kubectl([
        "patch", "virtualservice", "prompt-api-canary-vs",
        "-n", namespace,
        "--type=merge",
        f"--patch={json.dumps(patch)}",
    ])


def rollback(namespace: str, stable_tag: str, canary_tag: str, reason: str) -> None:
    """Immediately revert all traffic to stable, delete canary deployment."""
    logger.error("🚨 ROLLBACK TRIGGERED: %s", reason)

    # 1. Route 100% to stable
    set_canary_weights(namespace, canary_weight=0, stable_weight=100)

    # 2. Delete canary deployment
    _kubectl(["delete", "deployment", "prompt-api-canary",
              "-n", namespace, "--ignore-not-found=true"])

    # 3. Delete canary service
    _kubectl(["delete", "service", "prompt-api-canary",
              "-n", namespace, "--ignore-not-found=true"])

    # 4. Annotate the stable deployment with rollback metadata
    _kubectl([
        "annotate", "deployment", "prompt-api-stable",
        "-n", namespace,
        f"canary.prompt-intel/last-rollback={datetime.now(timezone.utc).isoformat()}",
        f"canary.prompt-intel/rolled-back-tag={canary_tag}",
        f"canary.prompt-intel/rollback-reason={reason[:200]}",
        "--overwrite",
    ])

    logger.error(
        "✅ Rollback complete. Traffic 100%% on stable (%s). "
        "Canary (%s) deleted.",
        stable_tag, canary_tag,
    )


def promote(namespace: str, canary_tag: str) -> None:
    """Promote canary to stable: re-tag stable deployment image, delete canary."""
    logger.info("🎉 Promoting canary %s -> stable", canary_tag)

    # 1. Update stable deployment image to canary tag
    _kubectl([
        "set", "image",
        "deployment/prompt-api-stable",
        f"api=gcr.io/{os.getenv('PROJECT_ID', 'PROJECT_ID')}/api:{canary_tag}",
        "-n", namespace,
    ])

    # 2. Wait for stable rollout with the new image
    _kubectl([
        "rollout", "status", "deployment/prompt-api-stable",
        "-n", namespace, "--timeout=300s",
    ])

    # 3. Route 100% to (now-updated) stable
    set_canary_weights(namespace, canary_weight=0, stable_weight=100)

    # 4. Clean up canary deployment
    _kubectl(["delete", "deployment", "prompt-api-canary",
              "-n", namespace, "--ignore-not-found=true"])
    _kubectl(["delete", "service", "prompt-api-canary",
              "-n", namespace, "--ignore-not-found=true"])

    # 5. Annotate
    _kubectl([
        "annotate", "deployment", "prompt-api-stable",
        "-n", namespace,
        f"canary.prompt-intel/promoted-tag={canary_tag}",
        f"canary.prompt-intel/promoted-at={datetime.now(timezone.utc).isoformat()}",
        "--overwrite",
    ])

    logger.info("✅ Promotion complete. Stable now running %s.", canary_tag)


# ── Main observation loop ─────────────────────────────────────────

def observe(
    stage: int,
    canary_weight: int,
    stable_weight: int,
    min_clean_polls: int,
    observation_minutes: int,
    namespace: str,
    prom_url: str,
    canary_tag: str,
    stable_tag: str,
) -> bool:
    """
    Poll Prometheus for `observation_minutes`. Require `min_clean_polls`
    consecutive clean readings before declaring the stage healthy.
    Returns True if stage passed, False if rollback was triggered.
    """
    set_canary_weights(namespace, canary_weight, stable_weight)

    deadline = time.monotonic() + observation_minutes * 60
    clean_polls = 0
    window = f"{min(observation_minutes, 5)}m"

    logger.info(
        "Stage %d: canary=%d%% stable=%d%% | "
        "observing %d min, need %d clean polls",
        stage, canary_weight, stable_weight,
        observation_minutes, min_clean_polls,
    )

    while time.monotonic() < deadline:
        canary_err  = get_canary_error_rate(prom_url, window)
        stable_err  = get_stable_error_rate(prom_url, window)
        canary_p99  = get_canary_p99_latency(prom_url, window)
        stable_p99  = get_stable_p99_latency(prom_url, window)

        # Log current readings
        logger.info(
            "Poll %d/%d | canary err=%.3f%% p99=%.0fms | stable err=%.3f%% p99=%.0fms",
            clean_polls + 1, min_clean_polls,
            (canary_err or 0) * 100,
            (canary_p99 or 0) * 1000,
            (stable_err or 0) * 100,
            (stable_p99 or 0) * 1000,
        )

        # ── Rollback conditions ───────────────────────────────────
        rollback_reason = None

        if canary_err is not None and canary_err > ERROR_RATE_THRESHOLD:
            rollback_reason = (
                f"Canary error rate {canary_err:.2%} > threshold {ERROR_RATE_THRESHOLD:.2%}"
            )

        if (canary_p99 is not None and stable_p99 is not None
                and stable_p99 > 0
                and canary_p99 / stable_p99 > LATENCY_RATIO_MAX):
            rollback_reason = (
                f"Canary p99 latency {canary_p99*1000:.0f}ms is "
                f"{canary_p99/stable_p99:.1f}× stable ({stable_p99*1000:.0f}ms) "
                f"-- exceeds {LATENCY_RATIO_MAX}× threshold"
            )

        if rollback_reason:
            rollback(namespace, stable_tag, canary_tag, rollback_reason)
            return False

        # ── Advance clean poll counter ────────────────────────────
        clean_polls += 1
        if clean_polls >= min_clean_polls:
            logger.info("✅ Stage %d passed -- %d clean polls", stage, clean_polls)
            return True

        time.sleep(POLL_INTERVAL_SECONDS)

    # Observation window expired without enough clean polls -- rollback
    rollback(
        namespace, stable_tag, canary_tag,
        f"Stage {stage}: observation window expired with only {clean_polls}/{min_clean_polls} clean polls",
    )
    return False


# ── CLI entry point ───────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Canary rollback controller")
    parser.add_argument("--stage", type=int, required=True, choices=[1, 2, 3, 4])
    parser.add_argument("--canary-tag", required=True)
    parser.add_argument("--stable-tag", required=True, default="stable")
    parser.add_argument("--namespace", default="prompt-intel")
    parser.add_argument("--prometheus-url",
                        default=os.getenv("PROMETHEUS_URL",
                                          "http://prometheus.monitoring.svc:9090"))
    parser.add_argument("--observation-minutes", type=int, default=None)
    args = parser.parse_args()

    canary_weight, stable_weight, min_polls = STAGES[args.stage]
    obs_minutes = args.observation_minutes or (5 if args.stage == 1 else 10)

    passed = observe(
        stage=args.stage,
        canary_weight=canary_weight,
        stable_weight=stable_weight,
        min_clean_polls=min_polls,
        observation_minutes=obs_minutes,
        namespace=args.namespace,
        prom_url=args.prometheus_url,
        canary_tag=args.canary_tag,
        stable_tag=args.stable_tag,
    )

    if args.stage == 4 and passed:
        promote(args.namespace, args.canary_tag)

    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
