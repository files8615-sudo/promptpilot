"""
services/routing_optimization/provider_scorecard.py
===================================================
Maintains real-time SLA metrics (latency, error rate, quality) for LLM providers
using a rolling window stored in Redis.
"""

from dataclasses import dataclass
from typing import Dict
import time

@dataclass
class ProviderMetrics:
    latency_ms: float = 500.0
    error_rate: float = 0.0
    quality_score: float = 1.0 # 0.0 to 1.0 scale
    last_updated: float = 0.0

class ProviderScorecard:
    def __init__(self, redis_client):
        self.redis = redis_client
        self.window_size_seconds = 300 # 5 minute rolling window

    async def get_all_metrics(self) -> Dict[str, ProviderMetrics]:
        """Fetches aggregated metrics for all providers from Redis."""
        # Stubbed implementation for memory-backed retrieval
        # In production, this executes a Redis pipeline evaluating recent ZSET data
        
        # Example default state representing a healthy ecosystem
        return {
            "groq": ProviderMetrics(latency_ms=250.0, error_rate=0.01, quality_score=0.85, last_updated=time.time()),
            "openai": ProviderMetrics(latency_ms=800.0, error_rate=0.0, quality_score=0.98, last_updated=time.time()),
            "anthropic": ProviderMetrics(latency_ms=650.0, error_rate=0.02, quality_score=0.99, last_updated=time.time())
        }

    async def record_latency(self, provider: str, latency_ms: float):
        """Records a successful request latency."""
        key = f"sla:latency:{provider}"
        now = time.time()
        # Redis ZADD with score=timestamp
        await self.redis.zadd(key, {str(latency_ms): now})
        await self._trim_window(key, now)

    async def record_error(self, provider: str):
        """Records an API error or timeout."""
        key = f"sla:errors:{provider}"
        now = time.time()
        await self.redis.zadd(key, {str(now): now})
        await self._trim_window(key, now)

    async def _trim_window(self, key: str, current_time: float):
        """Removes data points older than the window size."""
        cutoff = current_time - self.window_size_seconds
        await self.redis.zremrangebyscore(key, "-inf", cutoff)
