import csv
import datetime as dt
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
LOAD_DIR = ROOT / "tests" / "load"
RESULTS_DIR = ROOT / "tests" / "reports" / "load"


def _read_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _run_cmd(cmd: list[str], cwd: Path | None = None, timeout: int | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _collect_docker_stats(stop_event: threading.Event, csv_path: Path, interval_seconds: int) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["timestamp_utc", "container", "cpu_perc", "mem_usage", "mem_perc", "net_io", "block_io", "pids"])

        while not stop_event.is_set():
            stats_cmd = [
                "docker",
                "stats",
                "--no-stream",
                "--format",
                "{{.Name}},{{.CPUPerc}},{{.MemUsage}},{{.MemPerc}},{{.NetIO}},{{.BlockIO}},{{.PIDs}}",
            ]
            out = _run_cmd(stats_cmd)
            now = dt.datetime.utcnow().isoformat()

            if out.returncode == 0 and out.stdout.strip():
                for line in out.stdout.strip().splitlines():
                    parts = [x.strip() for x in line.split(",")]
                    if len(parts) == 7:
                        writer.writerow([now] + parts)
                f.flush()

            stop_event.wait(interval_seconds)


def _collect_redis_snapshots(stop_event: threading.Event, output_path: Path, interval_seconds: int) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        while not stop_event.is_set():
            now = dt.datetime.utcnow().isoformat()
            info_cmd = ["docker", "compose", "exec", "-T", "redis", "redis-cli", "info", "stats"]
            out = _run_cmd(info_cmd)
            f.write(f"\n--- {now} ---\n")
            if out.returncode == 0:
                f.write(out.stdout.strip() + "\n")
            else:
                f.write(f"ERROR: {out.stderr.strip()}\n")
            f.flush()
            stop_event.wait(interval_seconds)


def _metric_value(summary: dict, metric: str, key: str, default: float = 0.0) -> float:
    try:
        metric_obj = summary["metrics"][metric]
        if key in metric_obj:
            return float(metric_obj[key])
        values = metric_obj.get("values", {})
        if key in values:
            return float(values[key])
        if key == "rate":
            if "value" in metric_obj:
                return float(metric_obj["value"])
            if "count" in metric_obj:
                return float(metric_obj["count"])
        if key in {"p(95)", "p95"} and "p(95)" in metric_obj:
            return float(metric_obj["p(95)"])
        if key in {"p(99)", "p99"} and "p(99)" in metric_obj:
            return float(metric_obj["p(99)"])
        return default
    except Exception:
        return default


def _thresholds_ok(summary: dict, metric: str) -> bool:
    try:
        thresholds = summary["metrics"][metric].get("thresholds", {})
        if not thresholds:
            return True
        status = []
        for value in thresholds.values():
            if isinstance(value, bool):
                status.append(value)
            elif isinstance(value, dict):
                status.append(bool(value.get("ok", False)))
            else:
                status.append(False)
        return all(status)
    except Exception:
        return False


def run_phase(config: dict, phase: dict) -> dict:
    phase_name = phase["name"]
    timestamp = dt.datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    summary_path = RESULTS_DIR / f"{phase_name}_{timestamp}.summary.json"
    log_path = RESULTS_DIR / f"{phase_name}_{timestamp}.k6.log.txt"

    env = os.environ.copy()
    env.update(
        {
            "PHASE": phase_name,
            "BASE_URL": config["target"]["base_url"],
            "ENDPOINT": config["target"]["endpoint"],
            "P95_MS": str(config["slo"]["p95_ms"]),
            "P99_MS": str(config["slo"]["p99_ms"]),
            "ERROR_RATE_MAX": str(config["slo"]["error_rate_max"]),
            "QUEUE_ACCEPTANCE_MIN": str(config["slo"]["queue_acceptance_min"]),
        }
    )

    phase_to_env = {
        "baseline_staged": {
            "START_RATE": str(phase.get("start_rate", 100)),
            "PRE_ALLOCATED_VUS": str(phase.get("pre_allocated_vus", 200)),
            "MAX_VUS": str(phase.get("max_vus", 2500)),
            "STAGES_JSON": json.dumps(
                [
                    {"target": int(s.get("target_rate", 100)), "duration": str(s.get("duration", "45s"))}
                    for s in phase.get("stages", [])
                ]
            ),
        },
        "ramp_hold": {
            "START_RATE": str(phase.get("start_rate", 100)),
            "TARGET_RATE": str(phase.get("target_rate", 1000)),
            "RAMP_DURATION": str(phase.get("ramp_duration", "2m")),
            "HOLD_DURATION": str(phase.get("hold_duration", "3m")),
            "PRE_ALLOCATED_VUS": str(phase.get("pre_allocated_vus", 200)),
            "MAX_VUS": str(phase.get("max_vus", 2500)),
        },
        "spike": {
            "TARGET_RATE": str(phase.get("target_rate", 1400)),
            "DURATION": str(phase.get("duration", "60s")),
            "PRE_ALLOCATED_VUS": str(phase.get("pre_allocated_vus", 200)),
            "MAX_VUS": str(phase.get("max_vus", 2800)),
        },
        "soak": {
            "TARGET_RATE": str(phase.get("target_rate", 750)),
            "DURATION": str(phase.get("duration", "10m")),
            "PRE_ALLOCATED_VUS": str(phase.get("pre_allocated_vus", 200)),
            "MAX_VUS": str(phase.get("max_vus", 2200)),
        },
    }
    env.update(phase_to_env.get(phase_name, {}))

    k6_script = LOAD_DIR / "k6_scenarios.js"
    cmd = ["k6", "run", str(k6_script), "--summary-export", str(summary_path)]
    run = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, env=env, check=False)
    log_path.write_text((run.stdout or "") + "\n" + (run.stderr or ""), encoding="utf-8")

    if not summary_path.exists():
        return {
            "phase": phase_name,
            "status": "FAIL",
            "reason": "k6 failed",
            "k6_returncode": run.returncode,
            "log_file": str(log_path),
            "summary_file": str(summary_path),
        }

    summary = _read_json(summary_path)
    p95 = _metric_value(summary, "http_req_duration", "p(95)")
    p99 = _metric_value(summary, "http_req_duration", "p(99)")
    err_rate = _metric_value(summary, "http_req_failed", "rate")
    acceptance = _metric_value(summary, "accepted_rate", "rate")
    req_rate = _metric_value(summary, "http_reqs", "rate")

    gates_ok = (
        p95 <= float(config["slo"]["p95_ms"])
        and p99 <= float(config["slo"]["p99_ms"])
        and err_rate <= float(config["slo"]["error_rate_max"])
        and acceptance >= float(config["slo"]["queue_acceptance_min"])
        and _thresholds_ok(summary, "http_req_duration")
        and _thresholds_ok(summary, "http_req_failed")
        and _thresholds_ok(summary, "accepted_rate")
    )

    return {
        "phase": phase_name,
        "status": "PASS" if gates_ok else "FAIL",
        "gates_ok": gates_ok,
        "k6_returncode": run.returncode,
        "metrics": {
            "http_reqs_rate": req_rate,
            "p95_ms": p95,
            "p99_ms": p99,
            "error_rate": err_rate,
            "queue_acceptance_rate": acceptance,
        },
        "log_file": str(log_path),
        "summary_file": str(summary_path),
    }


def run_load_suite(config_path: Path | None = None) -> dict:
    config = _read_json(config_path or (LOAD_DIR / "config.json"))
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    if shutil.which("k6") is None:
        return {
            "status": "FAIL",
            "reason": "k6_not_found",
            "message": "Install k6 and make sure it is available on PATH.",
        }

    monitor_stop = threading.Event()
    timestamp = dt.datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    stats_csv = RESULTS_DIR / f"docker_stats_{timestamp}.csv"
    redis_log = RESULTS_DIR / f"redis_info_{timestamp}.log"
    interval = int(config.get("observability", {}).get("docker_stats_interval_seconds", 5))

    stats_thread = threading.Thread(
        target=_collect_docker_stats,
        args=(monitor_stop, stats_csv, interval),
        daemon=True,
    )
    redis_thread = threading.Thread(
        target=_collect_redis_snapshots,
        args=(monitor_stop, redis_log, interval),
        daemon=True,
    )

    stats_thread.start()
    redis_thread.start()

    phase_results = []
    suite_status = "PASS"
    started_at = dt.datetime.utcnow().isoformat()

    require_baseline_gate = bool(config.get("load_profile", {}).get("require_baseline_pass_for_heavy_phases", True))
    baseline_passed = None

    try:
        for phase in config["load_profile"]["phases"]:
            if not phase.get("enabled", True):
                continue

            phase_name = phase.get("name", "")
            is_heavy_phase = phase_name in {"ramp_hold", "spike", "soak"}
            if require_baseline_gate and is_heavy_phase and baseline_passed is False:
                phase_results.append(
                    {
                        "phase": phase_name,
                        "status": "SKIPPED",
                        "reason": "baseline_staged_failed",
                    }
                )
                continue

            result = run_phase(config, phase)
            phase_results.append(result)
            if phase_name == "baseline_staged":
                baseline_passed = result.get("status") == "PASS"
            if result.get("status") != "PASS":
                suite_status = "FAIL"
    finally:
        monitor_stop.set()
        stats_thread.join(timeout=5)
        redis_thread.join(timeout=5)

    finished_at = dt.datetime.utcnow().isoformat()
    report = {
        "status": suite_status,
        "target_rps_goal": 1000,
        "started_at_utc": started_at,
        "finished_at_utc": finished_at,
        "slo": config["slo"],
        "phases": phase_results,
        "observability": {
            "docker_stats_file": str(stats_csv),
            "redis_info_file": str(redis_log),
        },
    }
    report_path = RESULTS_DIR / "latest_load_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    result = run_load_suite()
    print(json.dumps(result, indent=2))
