"""
Provider Registry — Single Source of Truth for All LLM Providers

Manages 5 providers: OpenAI, Anthropic, Groq, Gemini, Minimax
Each provider has:
  - Per-model pricing (input/output tokens, USD)
  - Latency SLOs (p50, p95, p99)
  - Reliability metrics (success_rate, circuit state)
  - Region availability
  - Live health state (updated by HealthPoller)

Thread-safety: Registry is read-mostly. Mutations (health updates) use a
per-provider write lock. Snapshot reads are always consistent.

Import:
  from services.routing.provider_registry import get_registry, ProviderSpec
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from threading import RLock
from typing import Dict, List, Optional, Set

logger = logging.getLogger(__name__)


# ── Enums ──────────────────────────────────────────────────────────────────

class CircuitState(str, Enum):
    CLOSED   = "closed"     # normal — requests allowed
    OPEN     = "open"       # provider down — reject immediately
    HALF_OPEN = "half_open" # probe in progress


class Region(str, Enum):
    GLOBAL   = "global"
    US       = "us"
    EU       = "eu"
    ASIA     = "asia"
    INDIA    = "india"


# ── Provider + Model data classes ─────────────────────────────────────────

@dataclass
class ModelPricing:
    """USD cost per 1M tokens."""
    model_id: str
    input_cost_per_1m:   float    # USD per 1M input tokens
    output_cost_per_1m:  float    # USD per 1M output tokens
    context_window:      int      # max context tokens
    max_output_tokens:   int
    supports_streaming:  bool = True
    supports_functions:  bool = False
    tier: str = "mid"             # cheap | mid | high


@dataclass
class LatencyProfile:
    """Historical latency observations (rolling 1h window)."""
    p50_ms:  float = 500.0
    p95_ms:  float = 2000.0
    p99_ms:  float = 5000.0
    ttft_ms: float = 300.0       # time-to-first-token
    tps:     float = 50.0        # tokens per second (output throughput)
    sample_count: int = 0


@dataclass
class ReliabilityMetrics:
    """Rolling reliability stats (1h window)."""
    success_rate:        float = 1.0      # 0.0–1.0
    error_rate_5xx:      float = 0.0
    error_rate_4xx:      float = 0.0
    timeout_rate:        float = 0.0
    consecutive_errors:  int   = 0
    circuit_state:       CircuitState = CircuitState.CLOSED
    circuit_opened_at:   Optional[float] = None   # monotonic timestamp
    circuit_half_open_at: Optional[float] = None


@dataclass
class CostSnapshot:
    """Immutable cost snapshot used in routing decisions."""
    provider:  str
    model:     str
    input_cost_per_1m:  float
    output_cost_per_1m: float
    snapshot_at: float = field(default_factory=time.monotonic)

    def estimate_cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        return (
            (input_tokens  / 1_000_000) * self.input_cost_per_1m +
            (output_tokens / 1_000_000) * self.output_cost_per_1m
        )


@dataclass
class ProviderSpec:
    """
    Complete provider specification.
    Mutable fields (latency, reliability) are updated by HealthPoller.
    Immutable fields (pricing, regions) are loaded from config.
    """
    provider_id:    str              # groq | openai | anthropic | gemini | minimax
    display_name:   str
    regions:        Set[Region]      # where this provider is available
    models:         Dict[str, ModelPricing]   # model_id -> pricing
    base_url:       str
    api_key_env:    str              # env var holding the API key

    # Live metrics — updated continuously
    latency:        LatencyProfile = field(default_factory=LatencyProfile)
    reliability:    ReliabilityMetrics = field(default_factory=ReliabilityMetrics)

    # Routing weights (0–1) — recomputed by DynamicWeighter
    routing_weight: float = 1.0

    # Admin controls
    is_enabled:     bool  = True
    is_primary:     bool  = True    # False = fallback-only
    priority:       int   = 0       # higher = preferred when weights equal

    def is_available(self) -> bool:
        return (
            self.is_enabled
            and self.reliability.circuit_state != CircuitState.OPEN
        )

    def cost_snapshot(self, model_id: str) -> Optional[CostSnapshot]:
        m = self.models.get(model_id)
        if not m:
            return None
        return CostSnapshot(
            provider=self.provider_id,
            model=model_id,
            input_cost_per_1m=m.input_cost_per_1m,
            output_cost_per_1m=m.output_cost_per_1m,
        )


# ── Provider catalogue ────────────────────────────────────────────────────

def _build_provider_catalogue() -> Dict[str, ProviderSpec]:
    """
    Static provider catalogue with production pricing (May 2026).
    Prices are periodically updated via admin endpoint / config reload.
    Source: official provider pricing pages.
    """
    return {
        "groq": ProviderSpec(
            provider_id="groq",
            display_name="Groq",
            regions={Region.GLOBAL, Region.US},
            base_url="https://api.groq.com/openai/v1",
            api_key_env="GROQ_API_KEY",
            priority=10,         # cheapest → highest routing priority for cheap tier
            models={
                "llama-3.1-8b-instant": ModelPricing(
                    model_id="llama-3.1-8b-instant",
                    input_cost_per_1m=0.05,
                    output_cost_per_1m=0.08,
                    context_window=131072,
                    max_output_tokens=8192,
                    tier="cheap",
                ),
                "llama-3.3-70b-versatile": ModelPricing(
                    model_id="llama-3.3-70b-versatile",
                    input_cost_per_1m=0.59,
                    output_cost_per_1m=0.79,
                    context_window=131072,
                    max_output_tokens=32768,
                    tier="mid",
                ),
                "mixtral-8x7b-32768": ModelPricing(
                    model_id="mixtral-8x7b-32768",
                    input_cost_per_1m=0.24,
                    output_cost_per_1m=0.24,
                    context_window=32768,
                    max_output_tokens=32768,
                    tier="mid",
                ),
                "gemma2-9b-it": ModelPricing(
                    model_id="gemma2-9b-it",
                    input_cost_per_1m=0.20,
                    output_cost_per_1m=0.20,
                    context_window=8192,
                    max_output_tokens=8192,
                    tier="cheap",
                ),
                "llama-3.1-70b-versatile": ModelPricing(
                    model_id="llama-3.1-70b-versatile",
                    input_cost_per_1m=0.59,
                    output_cost_per_1m=0.79,
                    context_window=131072,
                    max_output_tokens=8192,
                    tier="mid",
                ),
            },
            latency=LatencyProfile(p50_ms=180, p95_ms=400, p99_ms=800, ttft_ms=80, tps=250),
        ),

        "openai": ProviderSpec(
            provider_id="openai",
            display_name="OpenAI",
            regions={Region.GLOBAL, Region.US, Region.EU},
            base_url="https://api.openai.com/v1",
            api_key_env="OPENAI_API_KEY",
            priority=5,
            models={
                "gpt-4o-mini": ModelPricing(
                    model_id="gpt-4o-mini",
                    input_cost_per_1m=0.15,
                    output_cost_per_1m=0.60,
                    context_window=128000,
                    max_output_tokens=16384,
                    supports_functions=True,
                    tier="high",
                ),
                "gpt-4o": ModelPricing(
                    model_id="gpt-4o",
                    input_cost_per_1m=2.50,
                    output_cost_per_1m=10.00,
                    context_window=128000,
                    max_output_tokens=16384,
                    supports_functions=True,
                    tier="high",
                ),
                "gpt-4o-2024-11-20": ModelPricing(
                    model_id="gpt-4o-2024-11-20",
                    input_cost_per_1m=2.50,
                    output_cost_per_1m=10.00,
                    context_window=128000,
                    max_output_tokens=16384,
                    supports_functions=True,
                    tier="high",
                ),
            },
            latency=LatencyProfile(p50_ms=600, p95_ms=2000, p99_ms=4000, ttft_ms=300, tps=60),
        ),

        "anthropic": ProviderSpec(
            provider_id="anthropic",
            display_name="Anthropic",
            regions={Region.GLOBAL, Region.US},
            base_url="https://api.anthropic.com/v1",
            api_key_env="ANTHROPIC_API_KEY",
            priority=5,
            models={
                "claude-3-5-haiku-20241022": ModelPricing(
                    model_id="claude-3-5-haiku-20241022",
                    input_cost_per_1m=0.80,
                    output_cost_per_1m=4.00,
                    context_window=200000,
                    max_output_tokens=8192,
                    tier="high",
                ),
                "claude-3-5-sonnet-20241022": ModelPricing(
                    model_id="claude-3-5-sonnet-20241022",
                    input_cost_per_1m=3.00,
                    output_cost_per_1m=15.00,
                    context_window=200000,
                    max_output_tokens=8192,
                    tier="high",
                ),
                "claude-3-haiku-20240307": ModelPricing(
                    model_id="claude-3-haiku-20240307",
                    input_cost_per_1m=0.25,
                    output_cost_per_1m=1.25,
                    context_window=200000,
                    max_output_tokens=4096,
                    tier="mid",
                ),
            },
            latency=LatencyProfile(p50_ms=700, p95_ms=2500, p99_ms=5000, ttft_ms=400, tps=55),
        ),

        "gemini": ProviderSpec(
            provider_id="gemini",
            display_name="Google Gemini",
            regions={Region.GLOBAL, Region.US, Region.EU, Region.ASIA, Region.INDIA},
            base_url="https://generativelanguage.googleapis.com/v1beta",
            api_key_env="GEMINI_API_KEY",
            priority=7,
            models={
                "gemini-2.0-flash": ModelPricing(
                    model_id="gemini-2.0-flash",
                    input_cost_per_1m=0.10,
                    output_cost_per_1m=0.40,
                    context_window=1048576,
                    max_output_tokens=8192,
                    tier="cheap",
                ),
                "gemini-2.0-flash-lite": ModelPricing(
                    model_id="gemini-2.0-flash-lite",
                    input_cost_per_1m=0.075,
                    output_cost_per_1m=0.30,
                    context_window=1048576,
                    max_output_tokens=8192,
                    tier="cheap",
                ),
                "gemini-1.5-pro": ModelPricing(
                    model_id="gemini-1.5-pro",
                    input_cost_per_1m=1.25,
                    output_cost_per_1m=5.00,
                    context_window=2097152,
                    max_output_tokens=8192,
                    tier="high",
                ),
                "gemini-2.0-flash-thinking-exp": ModelPricing(
                    model_id="gemini-2.0-flash-thinking-exp",
                    input_cost_per_1m=0.00,     # experimental / free tier
                    output_cost_per_1m=0.00,
                    context_window=32767,
                    max_output_tokens=8192,
                    tier="mid",
                ),
            },
            latency=LatencyProfile(p50_ms=350, p95_ms=900, p99_ms=2000, ttft_ms=150, tps=120),
        ),

        "minimax": ProviderSpec(
            provider_id="minimax",
            display_name="MiniMax",
            regions={Region.GLOBAL, Region.ASIA},
            base_url="https://api.minimaxi.chat/v1",
            api_key_env="MINIMAX_API_KEY",
            priority=3,
            models={
                "MiniMax-Text-01": ModelPricing(
                    model_id="MiniMax-Text-01",
                    input_cost_per_1m=0.20,
                    output_cost_per_1m=1.10,
                    context_window=1000192,
                    max_output_tokens=4096,
                    tier="mid",
                ),
                "abab6.5s-chat": ModelPricing(
                    model_id="abab6.5s-chat",
                    input_cost_per_1m=0.10,
                    output_cost_per_1m=0.10,
                    context_window=245760,
                    max_output_tokens=4096,
                    tier="cheap",
                ),
            },
            latency=LatencyProfile(p50_ms=450, p95_ms=1200, p99_ms=2500, ttft_ms=200, tps=80),
        ),
    }


# ── Registry ──────────────────────────────────────────────────────────────

class ProviderRegistry:
    """
    Thread-safe registry of all LLM providers.
    Health state is updated in-place by the health poller.
    """

    def __init__(self) -> None:
        self._providers: Dict[str, ProviderSpec] = _build_provider_catalogue()
        self._lock = RLock()

    def get(self, provider_id: str) -> Optional[ProviderSpec]:
        return self._providers.get(provider_id)

    def all_providers(self) -> List[ProviderSpec]:
        with self._lock:
            return list(self._providers.values())

    def available_providers(self, region: Optional[Region] = None) -> List[ProviderSpec]:
        with self._lock:
            result = [p for p in self._providers.values() if p.is_available()]
            if region:
                result = [p for p in result if region in p.regions or Region.GLOBAL in p.regions]
            return sorted(result, key=lambda p: -p.priority)

    def providers_for_tier(self, tier: str, region: Optional[Region] = None) -> List[ProviderSpec]:
        """Return available providers that have at least one model in the given tier."""
        available = self.available_providers(region)
        return [
            p for p in available
            if any(m.tier == tier for m in p.models.values())
        ]

    def models_for_tier(self, tier: str, provider_id: Optional[str] = None) -> List[ModelPricing]:
        """Return all model specs for a given tier, optionally filtered by provider."""
        with self._lock:
            result = []
            for p in self._providers.values():
                if provider_id and p.provider_id != provider_id:
                    continue
                if not p.is_available():
                    continue
                for m in p.models.values():
                    if m.tier == tier:
                        result.append(m)
            return sorted(result, key=lambda m: m.input_cost_per_1m)  # cheapest first

    def update_latency(
        self, provider_id: str, p50: float, p95: float, p99: float,
        ttft: float = 0, tps: float = 0,
    ) -> None:
        with self._lock:
            p = self._providers.get(provider_id)
            if not p:
                return
            # Exponential moving average (alpha=0.3) to smooth spikes
            a = 0.3
            p.latency.p50_ms  = a * p50  + (1 - a) * p.latency.p50_ms
            p.latency.p95_ms  = a * p95  + (1 - a) * p.latency.p95_ms
            p.latency.p99_ms  = a * p99  + (1 - a) * p.latency.p99_ms
            if ttft: p.latency.ttft_ms = a * ttft + (1 - a) * p.latency.ttft_ms
            if tps:  p.latency.tps     = a * tps  + (1 - a) * p.latency.tps
            p.latency.sample_count += 1

    def record_call_result(
        self, provider_id: str, success: bool, latency_ms: float
    ) -> None:
        """Update rolling reliability + circuit breaker logic."""
        with self._lock:
            p = self._providers.get(provider_id)
            if not p:
                return
            r = p.reliability

            if success:
                r.consecutive_errors = 0
                r.success_rate = 0.95 * r.success_rate + 0.05 * 1.0
                if r.circuit_state == CircuitState.HALF_OPEN:
                    r.circuit_state = CircuitState.CLOSED
                    r.circuit_opened_at = None
                    logger.info("circuit_breaker.closed provider=%s", provider_id)
            else:
                r.consecutive_errors += 1
                r.success_rate = 0.95 * r.success_rate + 0.05 * 0.0

                # Open circuit after 5 consecutive errors or <90% success rate
                if (r.consecutive_errors >= 5 or r.success_rate < 0.90):
                    if r.circuit_state == CircuitState.CLOSED:
                        r.circuit_state = CircuitState.OPEN
                        r.circuit_opened_at = time.monotonic()
                        logger.warning(
                            "circuit_breaker.opened provider=%s consecutive_errors=%d success_rate=%.2f",
                            provider_id, r.consecutive_errors, r.success_rate,
                        )

            # Auto half-open after 60s
            if (
                r.circuit_state == CircuitState.OPEN
                and r.circuit_opened_at
                and time.monotonic() - r.circuit_opened_at > 60
            ):
                r.circuit_state = CircuitState.HALF_OPEN
                r.circuit_half_open_at = time.monotonic()
                logger.info("circuit_breaker.half_open provider=%s", provider_id)

    def get_snapshot(self) -> List[Dict]:
        """Return a serialisable snapshot for cost snapshotting / analytics."""
        with self._lock:
            return [
                {
                    "provider":       p.provider_id,
                    "circuit":        p.reliability.circuit_state.value,
                    "success_rate":   round(p.reliability.success_rate, 4),
                    "latency_p50_ms": round(p.latency.p50_ms, 1),
                    "latency_p95_ms": round(p.latency.p95_ms, 1),
                    "routing_weight": round(p.routing_weight, 4),
                    "enabled":        p.is_enabled,
                    "models":         list(p.models.keys()),
                }
                for p in self._providers.values()
            ]

    def mark_enabled(self, provider_id: str, enabled: bool) -> None:
        with self._lock:
            p = self._providers.get(provider_id)
            if p:
                p.is_enabled = enabled
                logger.info("provider.%s provider=%s", "enabled" if enabled else "disabled", provider_id)


# ── Singleton ─────────────────────────────────────────────────────────────

_registry: Optional[ProviderRegistry] = None


def get_registry() -> ProviderRegistry:
    global _registry
    if _registry is None:
        _registry = ProviderRegistry()
    return _registry
