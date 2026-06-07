from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests
import websockets


PAYLOADS: list[dict[str, Any]] = [
    {
        "raw_prompt": "Design a secure, scalable prompt optimization backend with explicit rollout and observability.",
        "audience": "platform engineers",
        "output_format": "architecture plan",
        "tone": "technical",
        "target_mode": "architect",
        "enable_optimization": True,
    },
    {
        "raw_prompt": "Improve this support prompt and keep measurable outcomes.",
        "audience": "support leads",
        "output_format": "playbook",
        "tone": "professional",
        "target_mode": "pro",
        "enable_optimization": True,
    },
    {
        "raw_prompt": "Make this prompt concise and practical.",
        "audience": "general users",
        "output_format": "short answer",
        "tone": "clear",
        "target_mode": "fast",
        "enable_optimization": False,
    },
]


@dataclass
class RestResult:
    latency_ms: float
    ok: bool
    correctness_ok: bool


@dataclass
class WsResult:
    first_chunk_ms: float
    completion_ms: float
    ok: bool
    corruption: bool


def run_rest(base_url: str, requests_count: int, timeout_s: float) -> list[RestResult]:
    results: list[RestResult] = []
    for i in range(requests_count):
        payload = PAYLOADS[i % len(PAYLOADS)]
        start = time.perf_counter()
        ok = False
        correctness_ok = False
        try:
            res = requests.post(f"{base_url}/analyze-prompt", json=payload, timeout=timeout_s)
            latency_ms = (time.perf_counter() - start) * 1000
            ok = res.status_code == 200
            body = res.json() if ok else {}
            correctness_ok = bool(
                body.get("best_prompt")
                and body.get("analysis")
                and body.get("mode_compliance") is not None
            )
            results.append(RestResult(latency_ms=latency_ms, ok=ok, correctness_ok=correctness_ok))
        except Exception:
            latency_ms = (time.perf_counter() - start) * 1000
            results.append(RestResult(latency_ms=latency_ms, ok=False, correctness_ok=False))
    return results


async def run_ws_once(rest_base: str, ws_base: str, prompt: str, timeout_s: float) -> WsResult:
    start = time.perf_counter()
    first_chunk_ms = 0.0
    completion_ms = 0.0
    final_text = ""
    ok = False
    
    try:
        res = requests.post(
            f"{rest_base}/analyze-prompt",
            json={"raw_prompt": prompt, "target_mode": "architect", "enable_optimization": True},
            headers={"X-Loadtest-Bypass": "1"},
            timeout=timeout_s
        )
        if res.status_code != 200:
            return WsResult(0.0, 0.0, False, False)
        job_id = res.json().get("job_id")
        if not job_id:
            return WsResult(0.0, 0.0, False, False)
    except Exception:
        return WsResult(0.0, 0.0, False, False)

    try:
        async with websockets.connect(f"{ws_base}/ws/inline-optimize", open_timeout=timeout_s) as ws:
            await ws.send(
                json.dumps(
                    {
                        "job_id": job_id
                    }
                )
            )
            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=timeout_s)
                data = json.loads(raw)
                if data.get("type") == "chunk":
                    if first_chunk_ms <= 0:
                        first_chunk_ms = (time.perf_counter() - start) * 1000
                    final_text += data.get("delta", "")
                elif data.get("type") == "done":
                    completion_ms = (time.perf_counter() - start) * 1000
                    ok = True
                    break
                elif data.get("type") == "error":
                    break
    except Exception:
        pass

    corruption = any(token in final_text for token in ["cGoal", "Aystem", "Sade", "Prompcy"])
    return WsResult(
        first_chunk_ms=first_chunk_ms,
        completion_ms=completion_ms,
        ok=ok,
        corruption=corruption,
    )


async def run_ws(rest_base: str, ws_base: str, requests_count: int, timeout_s: float) -> list[WsResult]:
    out: list[WsResult] = []
    for i in range(requests_count):
        prompt = PAYLOADS[i % len(PAYLOADS)]["raw_prompt"]
        out.append(await run_ws_once(rest_base, ws_base, prompt, timeout_s))
    return out


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    sorted_vals = sorted(values)
    idx = min(len(sorted_vals) - 1, int((p / 100.0) * (len(sorted_vals) - 1)))
    return sorted_vals[idx]


def summarize(rest: list[RestResult], ws: list[WsResult]) -> dict[str, Any]:
    rest_lat = [x.latency_ms for x in rest]
    ws_first = [x.first_chunk_ms for x in ws if x.first_chunk_ms > 0]
    ws_done = [x.completion_ms for x in ws if x.completion_ms > 0]

    return {
        "rest": {
            "count": len(rest),
            "success_rate": round(sum(1 for x in rest if x.ok) / max(1, len(rest)), 4),
            "correctness_rate": round(sum(1 for x in rest if x.correctness_ok) / max(1, len(rest)), 4),
            "p50_ms": round(pct(rest_lat, 50), 2),
            "p95_ms": round(pct(rest_lat, 95), 2),
            "p99_ms": round(pct(rest_lat, 99), 2),
            "avg_ms": round(statistics.mean(rest_lat), 2) if rest_lat else 0.0,
        },
        "ws": {
            "count": len(ws),
            "success_rate": round(sum(1 for x in ws if x.ok) / max(1, len(ws)), 4),
            "corruption_count": sum(1 for x in ws if x.corruption),
            "first_chunk_p95_ms": round(pct(ws_first, 95), 2),
            "completion_p95_ms": round(pct(ws_done, 95), 2),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Fallback load runner (REST + WS)")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--ws-base", default="ws://127.0.0.1:8000")
    parser.add_argument("--rest-requests", type=int, default=40)
    parser.add_argument("--ws-requests", type=int, default=20)
    parser.add_argument("--timeout-s", type=float, default=20.0)
    parser.add_argument("--out", default="loadtest/results/smoke_runner.summary.json")
    args = parser.parse_args()

    rest_results = run_rest(args.base_url, args.rest_requests, args.timeout_s)
    ws_results = asyncio.run(run_ws(args.base_url, args.ws_base, args.ws_requests, args.timeout_s))
    summary = summarize(rest_results, ws_results)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"Summary written to {out_path}")


if __name__ == "__main__":
    main()

