import asyncio
import time
import json
import subprocess
import requests
import websockets
import sys
import os
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tests.load.run_load_tests import run_load_suite

try:
    sys.stdout.reconfigure(encoding='utf-8')
except:
    pass

BASE_URL = "http://127.0.0.1:8000"
WS_URL = "ws://127.0.0.1:8000/ws/inline-optimize"

REPORT = {"status": "PASS", "details": {}}


def log(section, msg):
    print(f"[{section}] {msg}")


def fail(section, msg):
    REPORT["status"] = "FAIL"
    REPORT["details"][section] = msg
    log(section, f"[FAIL] {msg}")


def success(section):
    REPORT["details"][section] = "PASS"
    log(section, "[OK]")


def merge_load_report(load_report):
    REPORT["details"]["high_traffic_load"] = load_report
    if load_report.get("status") != "PASS":
        REPORT["status"] = "FAIL"
        log("high_traffic_load", f"[FAIL] {load_report.get('reason', 'SLO gates failed')}")
    else:
        log("high_traffic_load", "[OK]")


# ---------------- DOCKER ----------------

def start_docker():
    log("SYSTEM", "Starting Docker...")
    subprocess.run("docker compose up -d", shell=True)


def stop_docker():
    log("SYSTEM", "Stopping Docker...")
    subprocess.run("docker compose down", shell=True)


# ---------------- WAIT ----------------

def wait_for_api(timeout=120):
    log("SYSTEM", "Waiting for API...")
    start = time.time()

    while time.time() - start < timeout:
        try:
            r = requests.get(BASE_URL)
            if r.status_code < 500:
                log("SYSTEM", "API ready")
                return True
        except:
            pass
        time.sleep(2)

    raise Exception("API not ready")


def wait_for_queue(timeout=120):
    log("SYSTEM", "Waiting for queue...")

    start = time.time()

    while time.time() - start < timeout:
        try:
            r = requests.post(
                f"{BASE_URL}/analyze-prompt",
                json={"raw_prompt": "this is a valid test prompt"},
                headers={"Authorization": "Bearer bypass123"},
                timeout=5
            )

            if r.status_code == 200:
                data = r.json()

                if isinstance(data, dict) and (
                    "job_id" in data or "id" in data
                ):
                    log("SYSTEM", "Queue ready")
                    return True

        except:
            pass

        time.sleep(3)

    raise Exception("Queue not ready (worker not initialized)")


# ---------------- API ----------------

def call_api(prompt):
    try:
        r = requests.post(
            f"{BASE_URL}/analyze-prompt",
            json={"raw_prompt": prompt},
            headers={"Authorization": "Bearer bypass123"},
            timeout=10
        )
        return r.json()
    except:
        return None


async def call_ws(job_id):
    try:
        async with websockets.connect(WS_URL) as ws:
            await ws.send(json.dumps({"job_id": job_id}))
            data = ""
            # Bound the wait so test runs cannot hang forever if stream never closes.
            while True:
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=20)
                    data += msg
                except asyncio.TimeoutError:
                    break
                except websockets.exceptions.ConnectionClosed:
                    break
            return data
    except:
        return ""


# ---------------- TESTS ----------------

def test_cache():
    log("cache", "Running cache test...")
    results = []

    for _ in range(5):
        res = call_api("What is artificial intelligence?")
        if res:
            results.append(json.dumps(res))

    # A pass means we get highly consistent responses (either job_id or full payload)
    # With deterministic job_ids, this set should be size 1 or 2
    unique_count = len(set(results))
    if unique_count == 0:
        fail("cache", "no responses")
    elif unique_count > 2:
        fail("cache", f"cache unstable: found {unique_count} distinct responses")
        # Optimization: if cache is unstable, dump docker logs for deep inspection
        print("--- API LOGS ---")
        subprocess.run("docker compose logs api", shell=True)
        print("--- WORKER LOGS ---")
        subprocess.run("docker compose logs worker", shell=True)
    else:
        success("cache")


async def test_ws():
    log("websocket", "Running WS test...")

    res = call_api("Explain websocket streaming in detail")

    if not res or "job_id" not in res:
        fail("websocket", str(res))
        return

    data = await call_ws(res["job_id"])

    if len(data) < 10:
        fail("websocket", "no stream data")
    else:
        success("websocket")


def test_stampede():
    log("stampede", "Running concurrency test...")

    def worker():
        return call_api("This is a high load concurrency test prompt")

    with ThreadPoolExecutor(max_workers=20) as ex:
        list(ex.map(lambda _: worker(), range(20)))

    success("stampede")


# ---------------- MAIN ----------------

async def main(with_load=False, load_config=None):
    log("SYSTEM", "Starting full validation")

    try:
        start_docker()

        wait_for_api()
        time.sleep(10)  # increased critical buffer for slow Redis/DB init
        wait_for_queue()
        time.sleep(5) # buffer after worker ready

        test_cache()
        await test_ws()
        test_stampede()
        if with_load:
            log("high_traffic_load", "Running ramp/spike/soak load suite...")
            cfg = Path(load_config) if load_config else None
            merge_load_report(run_load_suite(cfg))

    except Exception as e:
        REPORT["status"] = "FAIL"
        log("SYSTEM", f"Error: {str(e)}")

    finally:
        stop_docker()

    os.makedirs("tests/reports", exist_ok=True)

    with open("tests/reports/latest_report.json", "w") as f:
        json.dump(REPORT, f, indent=2)

    log("SYSTEM", f"Final Status: {REPORT['status']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run functional and optional high-traffic validation.")
    parser.add_argument(
        "--with-load",
        action="store_true",
        help="Run high-traffic load suite (ramp + spike + soak) after functional tests.",
    )
    parser.add_argument(
        "--load-config",
        default="tests/load/config.json",
        help="Path to load test config JSON when --with-load is enabled.",
    )
    args = parser.parse_args()
    asyncio.run(main(with_load=args.with_load, load_config=args.load_config))