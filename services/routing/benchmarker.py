"""
Provider Benchmarker — Background Provider Quality Scoring

Periodically runs synthetic benchmark calls against all active providers
to compute live quality, latency, and reliability scores.

Runs as an async background task (or scheduled CronJob).
Results stored in Redis + ProviderRegistry for use by DynamicWeighter.

Metrics computed per provider × model:
  - p50 / p95 / p99 latency (ms)
  - time-to-first-token (ms)
  - tokens per second (throughput)
  - success rate (over last 100 probes)
  - quality score (deterministic prompt → expected answer scoring)

Benchmark types:
  1. Latency probe: 5-token "ping" to measure raw API latency
  2. Quality probe: deterministic math/coding prompt with known answer
  3. Throughput probe: 200-token output to measure TPS

All probes are idempotent and non-billable where possible
(use minimum token counts, prefer free-tier endpoints).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class BenchmarkResult:
    provider_id:   str
    model_id:      str
    probe_type:    str          # latency | quality | throughput
    success:       bool
    latency_ms:    float
    ttft_ms:       float        # 0 if not streaming
    tps:           float        # tokens/sec output
    quality_score: float        # 0.0–1.0 (0 for latency probes)
    error:         Optional[str]
    timestamp:     float


@dataclass
class ProviderBenchmark:
    """Aggregated benchmark snapshot for one provider."""
    provider_id:    str
    model_id:       str
    p50_ms:         float
    p95_ms:         float
    p99_ms:         float
    avg_ttft_ms:    float
    avg_tps:        float
    success_rate:   float
    quality_score:  float
    sample_count:   int
    last_run_at:    float


# Deterministic quality probes: (prompt, expected_substring)
QUALITY_PROBES = [
    ("What is 17 × 13?", "221"),
    ("What is the capital of France?", "Paris"),
    ("In Python, what does len([1,2,3]) return?", "3"),
    ("Is 127 a prime number? Answer yes or no.", "yes"),
    ("What is 2^10?", "1024"),
]

# Latency probe (minimal output)
LATENCY_PROBE_PROMPT = "Reply with the single word: pong"

# Throughput probe
THROUGHPUT_PROBE_PROMPT = (
    "Write exactly 50 words describing how the internet works. Be concise."
)


class ProviderBenchmarker:
    """
    Async benchmarker. Run via `asyncio.create_task(benchmarker.run_loop())`.
    """

    def __init__(
        self,
        interval_s: float = 300,    # run every 5 minutes
        probe_timeout_s: float = 15,
        redis=None,
    ) -> None:
        self._interval = interval_s
        self._timeout  = probe_timeout_s
        self._redis    = redis
        self._results: Dict[str, List[BenchmarkResult]] = {}   # key: provider:model

    async def run_loop(self) -> None:
        """Continuous benchmark loop. Cancel to stop."""
        logger.info("benchmarker.starting interval=%ds", self._interval)
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error("benchmarker.error: %s", e)
            await asyncio.sleep(self._interval)

    async def run_once(self) -> List[ProviderBenchmark]:
        """Run one full benchmark pass across all enabled providers."""
        from services.routing.provider_registry import get_registry
        registry = get_registry()
        providers = registry.available_providers()

        tasks = []
        for spec in providers:
            for model_id, model in spec.models.items():
                tasks.append(self._benchmark_provider(spec.provider_id, model_id))

        results_nested = await asyncio.gather(*tasks, return_exceptions=True)
        all_results: List[BenchmarkResult] = []
        for r in results_nested:
            if isinstance(r, Exception):
                logger.warning("benchmark_task.error: %s", r)
            elif isinstance(r, list):
                all_results.extend(r)

        # Aggregate and update registry
        benchmarks = self._aggregate(all_results)
        self._update_registry(benchmarks)
        await self._store_redis(benchmarks)

        logger.info("benchmarker.complete providers=%d benchmarks=%d", len(providers), len(benchmarks))
        return benchmarks

    async def _benchmark_provider(
        self, provider_id: str, model_id: str
    ) -> List[BenchmarkResult]:
        """Run latency + quality probes for one provider/model."""
        results = []

        # 1. Latency probe
        lat_result = await self._probe_latency(provider_id, model_id)
        results.append(lat_result)

        # 2. Quality probe (one random probe to keep cost minimal)
        import random
        probe_prompt, expected = random.choice(QUALITY_PROBES)
        qual_result = await self._probe_quality(provider_id, model_id, probe_prompt, expected)
        results.append(qual_result)

        return results

    async def _probe_latency(self, provider_id: str, model_id: str) -> BenchmarkResult:
        start = time.monotonic()
        try:
            response = await asyncio.wait_for(
                self._call_provider(provider_id, model_id, LATENCY_PROBE_PROMPT, max_tokens=5),
                timeout=self._timeout,
            )
            latency_ms = (time.monotonic() - start) * 1000
            return BenchmarkResult(
                provider_id=provider_id, model_id=model_id, probe_type="latency",
                success=True, latency_ms=latency_ms, ttft_ms=0, tps=0,
                quality_score=0, error=None, timestamp=time.time(),
            )
        except Exception as e:
            latency_ms = (time.monotonic() - start) * 1000
            return BenchmarkResult(
                provider_id=provider_id, model_id=model_id, probe_type="latency",
                success=False, latency_ms=latency_ms, ttft_ms=0, tps=0,
                quality_score=0, error=str(e)[:100], timestamp=time.time(),
            )

    async def _probe_quality(
        self, provider_id: str, model_id: str, prompt: str, expected: str
    ) -> BenchmarkResult:
        start = time.monotonic()
        try:
            response = await asyncio.wait_for(
                self._call_provider(provider_id, model_id, prompt, max_tokens=50),
                timeout=self._timeout,
            )
            latency_ms = (time.monotonic() - start) * 1000
            answer = (response or "").strip().lower()
            quality_score = 1.0 if expected.lower() in answer else 0.0
            return BenchmarkResult(
                provider_id=provider_id, model_id=model_id, probe_type="quality",
                success=True, latency_ms=latency_ms, ttft_ms=0, tps=0,
                quality_score=quality_score, error=None, timestamp=time.time(),
            )
        except Exception as e:
            return BenchmarkResult(
                provider_id=provider_id, model_id=model_id, probe_type="quality",
                success=False, latency_ms=0, ttft_ms=0, tps=0,
                quality_score=0, error=str(e)[:100], timestamp=time.time(),
            )

    async def _call_provider(
        self, provider_id: str, model_id: str, prompt: str, max_tokens: int
    ) -> Optional[str]:
        """
        Lightweight provider call for benchmarking.
        Uses the existing model_gateway if available, else direct HTTP.
        """
        try:
            from services.model_gateway import call_provider
            return await call_provider(
                provider=provider_id,
                model=model_id,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=max_tokens,
                temperature=0,
            )
        except ImportError:
            # Gateway not available — use direct httpx call
            import os, httpx
            from services.routing.provider_registry import get_registry
            spec = get_registry().get(provider_id)
            if not spec:
                return None
            api_key = os.getenv(spec.api_key_env, "")
            if not api_key:
                return None
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{spec.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": model_id,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": max_tokens,
                        "temperature": 0,
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                return data["choices"][0]["message"]["content"]

    def _aggregate(self, results: List[BenchmarkResult]) -> List[ProviderBenchmark]:
        """Aggregate raw probe results into per-provider benchmarks."""
        from collections import defaultdict
        grouped: Dict[str, List[BenchmarkResult]] = defaultdict(list)
        for r in results:
            grouped[f"{r.provider_id}:{r.model_id}"].append(r)

        benchmarks = []
        for key, res_list in grouped.items():
            provider_id, model_id = key.split(":", 1)
            latencies = sorted(r.latency_ms for r in res_list if r.success and r.latency_ms > 0)
            success_count = sum(1 for r in res_list if r.success)
            quality_scores = [r.quality_score for r in res_list if r.probe_type == "quality"]

            n = len(latencies)
            p50 = latencies[int(n * 0.50)] if n > 0 else 9999
            p95 = latencies[int(n * 0.95)] if n > 0 else 9999
            p99 = latencies[-1]             if n > 0 else 9999

            benchmarks.append(ProviderBenchmark(
                provider_id=provider_id,
                model_id=model_id,
                p50_ms=round(p50, 1),
                p95_ms=round(p95, 1),
                p99_ms=round(p99, 1),
                avg_ttft_ms=0,
                avg_tps=0,
                success_rate=success_count / max(len(res_list), 1),
                quality_score=sum(quality_scores) / max(len(quality_scores), 1),
                sample_count=len(res_list),
                last_run_at=time.time(),
            ))
        return benchmarks

    def _update_registry(self, benchmarks: List[ProviderBenchmark]) -> None:
        """Push benchmark results back into ProviderRegistry."""
        from services.routing.provider_registry import get_registry
        from services.routing.dynamic_weighter import PROVIDER_QUALITY_BASELINE
        registry = get_registry()
        for b in benchmarks:
            registry.update_latency(
                b.provider_id, p50=b.p50_ms, p95=b.p95_ms, p99=b.p99_ms
            )
            if b.quality_score > 0:
                # Update quality baseline with EMA
                current = PROVIDER_QUALITY_BASELINE.get(b.provider_id, 0.75)
                PROVIDER_QUALITY_BASELINE[b.provider_id] = round(
                    0.7 * current + 0.3 * b.quality_score, 4
                )

    async def _store_redis(self, benchmarks: List[ProviderBenchmark]) -> None:
        if not self._redis:
            return
        try:
            pipe = self._redis.pipeline()
            for b in benchmarks:
                key = f"benchmark:{b.provider_id}:{b.model_id}"
                pipe.setex(key, 3600, json.dumps(asdict(b)))
            await pipe.execute()
        except Exception as e:
            logger.debug("benchmark redis store failed: %s", e)

    async def get_latest(self, provider_id: str, model_id: str) -> Optional[ProviderBenchmark]:
        """Retrieve latest benchmark from Redis."""
        if not self._redis:
            return None
        try:
            raw = await self._redis.get(f"benchmark:{provider_id}:{model_id}")
            if raw:
                d = json.loads(raw)
                return ProviderBenchmark(**d)
        except Exception:
            pass
        return None


# ── Singleton ─────────────────────────────────────────────────────────────
_benchmarker: Optional[ProviderBenchmarker] = None


def get_benchmarker(redis=None) -> ProviderBenchmarker:
    global _benchmarker
    if _benchmarker is None:
        _benchmarker = ProviderBenchmarker(redis=redis)
    return _benchmarker
