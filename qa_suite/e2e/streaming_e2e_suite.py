from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import httpx
import websockets


TERMINAL_STATUSES = {"completed", "failed", "unknown"}
WS_TERMINAL_TYPES = {"done", "error"}
PLAN_GATED_STATUSES = {401, 402, 403}


@dataclass
class CheckResult:
    name: str
    passed: bool
    details: str


@dataclass
class SuiteSummary:
    checks: list[CheckResult] = field(default_factory=list)

    def add(self, name: str, passed: bool, details: str) -> None:
        self.checks.append(CheckResult(name=name, passed=passed, details=details))

    @property
    def failed(self) -> list[CheckResult]:
        return [c for c in self.checks if not c.passed]

    def print_report(self) -> None:
        print("\n=== E2E STREAM/API SUITE REPORT ===")
        for item in self.checks:
            status = "PASS" if item.passed else "FAIL"
            print(f"[{status}] {item.name} :: {item.details}")
        print("------------------------------------")
        print(f"Total checks: {len(self.checks)}")
        print(f"Passed: {len(self.checks) - len(self.failed)}")
        print(f"Failed: {len(self.failed)}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Full E2E API + streaming validation suite.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--ws-url", default="ws://127.0.0.1:8000/ws/inline-optimize")
    parser.add_argument("--supabase-url", default="https://tacxcngpqwlwncqwyjhh.supabase.co")
    parser.add_argument("--anon-key", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--processing-start-max-ms", type=int, default=2500)
    parser.add_argument("--request-timeout-sec", type=int, default=60)
    parser.add_argument("--stream-timeout-sec", type=int, default=45)
    parser.add_argument("--use-loadtest-bypass", action="store_true")
    return parser.parse_args()


async def get_access_token(client: httpx.AsyncClient, args: argparse.Namespace) -> str:
    response = await client.post(
        f"{args.supabase_url}/auth/v1/token?grant_type=password",
        headers={"apikey": args.anon_key, "Content-Type": "application/json"},
        json={"email": args.email, "password": args.password},
        timeout=args.request_timeout_sec,
    )
    response.raise_for_status()
    data = response.json()
    token = data.get("access_token")
    if not token:
        raise RuntimeError("Supabase token response did not include access_token")
    return token


def build_prompt_payload(mode: str, use_bypass: bool = False) -> dict[str, Any]:
    target_mode = {
        "default": "auto",
        "deep_reasoning": "pro",
        "agent_mode": "architect",
        "developer_mode": "pro",
    }[mode]
    payload = {
        "raw_prompt": (
            "Design a secure, scalable prompt optimization backend with clear rollout steps, "
            "SLIs/SLOs, observability, and mitigation for failure modes."
        ),
        "audience": "platform engineers",
        "output_format": "architecture plan",
        "tone": "technical",
        "target_mode": target_mode,
        "enable_optimization": True,
        "compression_enabled": True,
        "target_reduction_pct": 35,
        "debug_mode": mode == "developer_mode",
    }
    if use_bypass:
        payload["loadtest_bypass"] = True
    return payload


def validate_done_metrics(done_payload: dict[str, Any]) -> tuple[bool, str]:
    required = ["mode_compliance", "compression_report", "predictability_report"]
    missing = [k for k in required if k not in done_payload or done_payload.get(k) in (None, {})]
    if missing:
        return False, f"missing done metrics: {', '.join(missing)}"
    return True, "done metrics present"


def _is_plan_gated(resp: httpx.Response) -> bool:
    if resp.status_code not in PLAN_GATED_STATUSES:
        return False
    try:
        payload = resp.json()
        detail = str(payload.get("detail") or "").lower()
    except Exception:
        detail = ""
    return (
        "plan" in detail
        or "quota" in detail
        or "budget" in detail
        or resp.status_code in {402, 403}
    )


def validate_no_duplicate_events(events: list[dict[str, Any]]) -> tuple[bool, str]:
    signatures = []
    for event in events:
        signatures.append(
            (
                event.get("event_id"),
                event.get("type"),
                (event.get("delta") or "")[:120],
                event.get("status"),
            )
        )
    dup_count = sum(count - 1 for count in Counter(signatures).values() if count > 1)
    if dup_count > 0:
        return False, f"duplicate event signatures detected: {dup_count}"
    return True, "no duplicate events"


def validate_chunk_order(events: list[dict[str, Any]]) -> tuple[bool, str]:
    chunks = [e for e in events if e.get("type") == "chunk"]
    if not chunks:
        return False, "no chunk events found"

    seq_values = [c.get("seq") for c in chunks if isinstance(c.get("seq"), int)]
    if seq_values:
        ordered = all(seq_values[i] > seq_values[i - 1] for i in range(1, len(seq_values)))
        return (ordered, "chunk seq values are strictly increasing" if ordered else "chunk seq order broken")

    # Fallback order check: chunk events must appear before done and preserve receive order.
    done_index = next((idx for idx, e in enumerate(events) if e.get("type") == "done"), -1)
    if done_index == -1:
        return False, "done event missing"
    chunk_indices = [idx for idx, e in enumerate(events) if e.get("type") == "chunk"]
    ordered = all(idx < done_index for idx in chunk_indices)
    return (ordered, "chunk ordering valid before done" if ordered else "chunk emitted after done")


async def run_mode_endpoints(
    client: httpx.AsyncClient,
    args: argparse.Namespace,
    auth_headers: dict[str, str],
    summary: SuiteSummary,
) -> None:
    base = args.base_url.rstrip("/")

    # 1) Default mode through standard prompt API.
    default_payload = build_prompt_payload("default", args.use_loadtest_bypass)
    default_resp = await client.post(
        f"{base}/analyze-prompt",
        json=default_payload,
        headers=auth_headers,
        timeout=args.request_timeout_sec,
    )
    ok_default = default_resp.status_code == 200
    default_json = default_resp.json() if ok_default else {}
    summary.add(
        "Default mode endpoint",
        ok_default,
        f"status={default_resp.status_code}",
    )
    if ok_default:
        has_best_prompt = bool(default_json.get("best_prompt"))
        summary.add("Default mode best_prompt", has_best_prompt, "best_prompt present" if has_best_prompt else "best_prompt missing")

    # 2) Deep reasoning mode endpoint.
    reasoning_resp = await client.post(
        f"{base}/mode/reasoning",
        json={"prompt": default_payload["raw_prompt"]},
        headers=auth_headers,
        timeout=args.request_timeout_sec,
    )
    reasoning_ok = reasoning_resp.status_code == 200
    reasoning_gated = _is_plan_gated(reasoning_resp)
    reasoning_json = reasoning_resp.json() if reasoning_ok else {}
    summary.add(
        "Deep reasoning endpoint",
        reasoning_ok or reasoning_gated,
        f"status={reasoning_resp.status_code}" + (" (plan-gated)" if reasoning_gated and not reasoning_ok else ""),
    )
    if reasoning_ok:
        summary.add(
            "Deep reasoning final_answer",
            bool(reasoning_json.get("final_answer")),
            "final_answer present" if reasoning_json.get("final_answer") else "final_answer missing",
        )

    # 3) Agent mode endpoint.
    agent_resp = await client.post(
        f"{base}/mode/agent",
        json={"task": default_payload["raw_prompt"], "max_steps": 5, "budget_usd": 0.10},
        headers=auth_headers,
        timeout=args.request_timeout_sec,
    )
    agent_ok = agent_resp.status_code == 200
    agent_gated = _is_plan_gated(agent_resp)
    agent_json = agent_resp.json() if agent_ok else {}
    summary.add(
        "Agent mode endpoint",
        agent_ok or agent_gated,
        f"status={agent_resp.status_code}" + (" (plan-gated)" if agent_gated and not agent_ok else ""),
    )
    if agent_ok:
        steps = agent_json.get("steps") or []
        summary.add("Agent mode steps", len(steps) > 0, f"steps={len(steps)}")

    # 4) Developer mode endpoint.
    dev_resp = await client.post(
        f"{base}/mode/developer",
        json={"raw_prompt": default_payload["raw_prompt"], "target_mode": "pro", "bypass_cache": False},
        headers=auth_headers,
        timeout=args.request_timeout_sec,
    )
    dev_ok = dev_resp.status_code == 200
    dev_json = dev_resp.json() if dev_ok else {}
    summary.add("Developer mode endpoint", dev_ok, f"status={dev_resp.status_code}")
    if dev_ok:
        summary.add("Developer mode debug payload", bool(dev_json.get("debug")), "debug present" if dev_json.get("debug") else "debug missing")


async def read_sse_events(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    timeout_sec: int,
) -> tuple[list[dict[str, Any]], float]:
    events: list[dict[str, Any]] = []
    start = time.perf_counter()
    first_event_latency_ms = -1.0

    async with client.stream("GET", url, headers={"Accept": "text/event-stream", **headers}, timeout=timeout_sec) as response:
        response.raise_for_status()
        buffer = ""
        async for chunk in response.aiter_text():
            buffer += chunk
            blocks = buffer.split("\n\n")
            buffer = blocks.pop() if blocks else ""
            for block in blocks:
                lines = [ln.strip() for ln in block.splitlines() if ln.strip() and not ln.startswith(":")]
                if not lines:
                    continue
                event: dict[str, Any] = {}
                for line in lines:
                    if line.startswith("id:"):
                        try:
                            event["event_id"] = int(line.split(":", 1)[1].strip())
                        except ValueError:
                            pass
                    elif line.startswith("event:"):
                        event["event"] = line.split(":", 1)[1].strip()
                    elif line.startswith("data:"):
                        raw = line.split(":", 1)[1].strip()
                        try:
                            payload = json.loads(raw)
                            event.update(payload)
                        except json.JSONDecodeError:
                            event["raw_data"] = raw

                if event:
                    if first_event_latency_ms < 0:
                        first_event_latency_ms = (time.perf_counter() - start) * 1000.0
                    events.append(event)
                    if event.get("status") in TERMINAL_STATUSES or event.get("type") in {"done", "error"}:
                        return events, first_event_latency_ms

    return events, first_event_latency_ms


async def run_sse_contract(
    client: httpx.AsyncClient,
    args: argparse.Namespace,
    auth_headers: dict[str, str],
    summary: SuiteSummary,
) -> None:
    base = args.base_url.rstrip("/")

    job_payload = build_prompt_payload("default", args.use_loadtest_bypass)
    enqueue_resp = await client.post(
        f"{base}/v2/jobs/analyze",
        json=job_payload,
        headers=auth_headers,
        timeout=args.request_timeout_sec,
    )
    enqueue_resp.raise_for_status()
    job_id = enqueue_resp.json()["job_id"]

    events, first_ms = await read_sse_events(
        client,
        f"{base}/v2/jobs/{job_id}/events",
        auth_headers,
        args.stream_timeout_sec,
    )

    summary.add(
        "SSE first event arrival",
        first_ms >= 0 and first_ms <= args.processing_start_max_ms,
        f"first_event_ms={first_ms:.2f}",
    )

    event_types = [e.get("type") for e in events]
    processing_seen = (
        "processing_started" in event_types
        or "accepted" in event_types
        or any(e.get("status") in {"queued", "running"} for e in events)
    )
    summary.add(
        "SSE processing_started event",
        processing_seen,
        "start signal observed" if processing_seen else "start signal missing",
    )

    order_ok, order_msg = validate_chunk_order(events)
    summary.add("SSE chunk ordering", order_ok, order_msg)

    done_event = next((e for e in events if e.get("type") == "done"), None)
    if not done_event:
        done_event = next((e for e in events if e.get("status") == "completed" and isinstance(e.get("result"), dict)), None)
    done_ok = False
    done_msg = "done event missing"
    if done_event and isinstance(done_event.get("result"), dict):
        done_ok, done_msg = validate_done_metrics(done_event["result"])
    summary.add("SSE done metrics", done_ok, done_msg)

    dup_ok, dup_msg = validate_no_duplicate_events(events)
    summary.add("SSE duplicate detection", dup_ok, dup_msg)


async def run_ws_contract(
    args: argparse.Namespace,
    token: str,
    summary: SuiteSummary,
) -> None:
    mode_payloads = [
        ("default", build_prompt_payload("default", args.use_loadtest_bypass)),
        ("deep_reasoning", build_prompt_payload("deep_reasoning", args.use_loadtest_bypass)),
        ("agent_mode", build_prompt_payload("agent_mode", args.use_loadtest_bypass)),
        ("developer_mode", build_prompt_payload("developer_mode", args.use_loadtest_bypass)),
    ]

    for mode_name, payload in mode_payloads:
        payload["token"] = token
        events: list[dict[str, Any]] = []
        first_event_ms = -1.0
        start = time.perf_counter()

        try:
            async with websockets.connect(args.ws_url, open_timeout=10, close_timeout=10) as ws:
                await ws.send(json.dumps(payload))

                while True:
                    raw = await asyncio.wait_for(ws.recv(), timeout=args.stream_timeout_sec)
                    event = json.loads(raw)
                    if first_event_ms < 0:
                        first_event_ms = (time.perf_counter() - start) * 1000.0
                    events.append(event)
                    if event.get("type") in WS_TERMINAL_TYPES:
                        break
        except Exception as exc:
            summary.add(f"WS {mode_name} connection", False, f"stream failed: {type(exc).__name__}: {exc!s}")
            continue

        summary.add(
            f"WS {mode_name} first event arrival",
            first_event_ms >= 0 and first_event_ms <= args.processing_start_max_ms,
            f"first_event_ms={first_event_ms:.2f}",
        )

        order_ok, order_msg = validate_chunk_order(events)
        summary.add(f"WS {mode_name} chunk ordering", order_ok, order_msg)

        done_event = next((e for e in events if e.get("type") == "done"), None)
        done_ok, done_msg = validate_done_metrics(done_event or {}) if done_event else (False, "done event missing")
        summary.add(f"WS {mode_name} done metrics", done_ok, done_msg)

        dup_ok, dup_msg = validate_no_duplicate_events(events)
        summary.add(f"WS {mode_name} duplicate detection", dup_ok, dup_msg)

        missing_event_ok = any(e.get("type") == "chunk" for e in events) and done_event is not None
        summary.add(
            f"WS {mode_name} missing events",
            missing_event_ok,
            "chunk+done present" if missing_event_ok else "missing chunk or done",
        )


async def main_async(args: argparse.Namespace) -> int:
    summary = SuiteSummary()

    async with httpx.AsyncClient() as client:
        token = await get_access_token(client, args)
        auth_headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        if args.use_loadtest_bypass:
            auth_headers["X-Loadtest-Bypass"] = "1"

        await run_mode_endpoints(client, args, auth_headers, summary)
        await run_sse_contract(client, args, auth_headers, summary)
        await run_ws_contract(args, token, summary)

    summary.print_report()
    return 1 if summary.failed else 0


def main() -> int:
    args = parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
