"""
Provider Registry & Capability Registry
Defines all AI providers with their capabilities, cost models, and SLA characteristics.
"""
from __future__ import annotations
import time
import math
import threading
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional


class ProviderTier(Enum):
    PREMIUM = "premium"        # Highest quality, highest cost
    STANDARD = "standard"      # Balanced quality/cost
    ECONOMY = "economy"        # Lower cost, acceptable quality
    EDGE = "edge"              # Ultra-low latency, local/cached


class Capability(Enum):
    TEXT_GENERATION = "text_generation"
    CODE_GENERATION = "code_generation"
    CHAT = "chat"
    SUMMARIZATION = "summarization"
    EMBEDDINGS = "embeddings"
    IMAGE_UNDERSTANDING = "image_understanding"
    IMAGE_GENERATION = "image_generation"
    AUDIO_TRANSCRIPTION = "audio_transcription"
    FUNCTION_CALLING = "function_calling"
    LONG_CONTEXT = "long_context"       # > 32k tokens
    REASONING = "reasoning"             # Chain-of-thought, complex reasoning
    STREAMING = "streaming"
    JSON_MODE = "json_mode"


class HealthStatus(Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"


@dataclass
class CostModel:
    """Cost per million tokens (USD)"""
    input_cost_per_mtok: float    # cost per 1M input tokens
    output_cost_per_mtok: float   # cost per 1M output tokens
    request_cost: float = 0.0     # per-request fixed cost
    image_cost: float = 0.0       # per-image cost
    embedding_cost_per_mtok: float = 0.0

    def estimate_cost(self, input_tokens: int, output_tokens: int) -> float:
        return (
            (input_tokens / 1_000_000) * self.input_cost_per_mtok
            + (output_tokens / 1_000_000) * self.output_cost_per_mtok
            + self.request_cost
        )


@dataclass
class SLAProfile:
    """Service Level Agreement characteristics"""
    p50_latency_ms: float     # typical latency
    p99_latency_ms: float     # tail latency
    availability: float       # e.g. 0.999 = 99.9%
    rate_limit_rpm: int       # requests per minute
    rate_limit_tpm: int       # tokens per minute
    max_context_tokens: int   # maximum context window
    max_output_tokens: int    # maximum output tokens


@dataclass
class ProviderHealth:
    """Runtime health state of a provider"""
    status: HealthStatus = HealthStatus.UNKNOWN
    success_rate: float = 1.0          # rolling window success rate
    avg_latency_ms: float = 0.0        # exponential moving average
    error_count: int = 0
    total_requests: int = 0
    last_error: Optional[str] = None
    last_check_ts: float = field(default_factory=time.time)
    circuit_state: str = "closed"      # closed / open / half-open
    score: float = 100.0               # composite health score 0-100

    # Exponential moving average parameters
    _alpha: float = 0.1
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def record_success(self, latency_ms: float):
        with self._lock:
            self.total_requests += 1
            self.avg_latency_ms = self._ema(self.avg_latency_ms, latency_ms)
            self.success_rate = self._ema(self.success_rate, 1.0)
            self._recompute_score()

    def record_failure(self, error: str):
        with self._lock:
            self.total_requests += 1
            self.error_count += 1
            self.last_error = error
            self.success_rate = self._ema(self.success_rate, 0.0)
            self._recompute_score()

    def _ema(self, current: float, new_value: float) -> float:
        if current == 0.0:
            return new_value
        return self._alpha * new_value + (1 - self._alpha) * current

    def _recompute_score(self):
        """Composite health score:
        - 60% weight on success rate
        - 40% weight on latency (normalized against 2000ms baseline)
        """
        latency_score = max(0.0, 100 - (self.avg_latency_ms / 2000) * 100)
        self.score = (0.6 * self.success_rate * 100) + (0.4 * latency_score)

        if self.success_rate > 0.98:
            self.status = HealthStatus.HEALTHY
        elif self.success_rate > 0.90:
            self.status = HealthStatus.DEGRADED
        else:
            self.status = HealthStatus.UNHEALTHY


@dataclass
class Provider:
    """Full definition of an AI provider"""
    id: str
    name: str
    tier: ProviderTier
    capabilities: set[Capability]
    cost_model: CostModel
    sla: SLAProfile
    base_url: str
    api_key_env: str
    region: str = "global"
    weight: float = 1.0        # load balancing weight
    enabled: bool = True
    tags: dict = field(default_factory=dict)
    health: ProviderHealth = field(default_factory=ProviderHealth)

    def supports(self, capability: Capability) -> bool:
        return capability in self.capabilities

    def can_handle(self, input_tokens: int, output_tokens: int) -> bool:
        return (
            input_tokens + output_tokens <= self.sla.max_context_tokens
            and output_tokens <= self.sla.max_output_tokens
        )

    def estimate_cost(self, input_tokens: int, output_tokens: int) -> float:
        return self.cost_model.estimate_cost(input_tokens, output_tokens)


# ─────────────────────────────────────────────
# PROVIDER REGISTRY  (all known providers)
# ─────────────────────────────────────────────

PROVIDER_REGISTRY: dict[str, Provider] = {

    # ── OpenAI ──────────────────────────────────────────────────────────────
    "openai-gpt4o": Provider(
        id="openai-gpt4o",
        name="OpenAI GPT-4o",
        tier=ProviderTier.PREMIUM,
        capabilities={
            Capability.TEXT_GENERATION, Capability.CHAT, Capability.CODE_GENERATION,
            Capability.SUMMARIZATION, Capability.FUNCTION_CALLING, Capability.IMAGE_UNDERSTANDING,
            Capability.STREAMING, Capability.JSON_MODE, Capability.REASONING, Capability.LONG_CONTEXT,
        },
        cost_model=CostModel(input_cost_per_mtok=5.00, output_cost_per_mtok=15.00),
        sla=SLAProfile(
            p50_latency_ms=800, p99_latency_ms=4000, availability=0.9995,
            rate_limit_rpm=10000, rate_limit_tpm=2_000_000,
            max_context_tokens=128_000, max_output_tokens=4096,
        ),
        base_url="https://api.openai.com/v1",
        api_key_env="OPENAI_API_KEY",
        region="us-east",
        weight=1.0,
    ),

    "openai-gpt4o-mini": Provider(
        id="openai-gpt4o-mini",
        name="OpenAI GPT-4o Mini",
        tier=ProviderTier.STANDARD,
        capabilities={
            Capability.TEXT_GENERATION, Capability.CHAT, Capability.CODE_GENERATION,
            Capability.SUMMARIZATION, Capability.FUNCTION_CALLING, Capability.STREAMING,
            Capability.JSON_MODE,
        },
        cost_model=CostModel(input_cost_per_mtok=0.15, output_cost_per_mtok=0.60),
        sla=SLAProfile(
            p50_latency_ms=400, p99_latency_ms=2000, availability=0.9995,
            rate_limit_rpm=30000, rate_limit_tpm=10_000_000,
            max_context_tokens=128_000, max_output_tokens=4096,
        ),
        base_url="https://api.openai.com/v1",
        api_key_env="OPENAI_API_KEY",
        region="us-east",
        weight=0.8,
    ),

    # ── Anthropic ────────────────────────────────────────────────────────────
    "anthropic-claude-sonnet": Provider(
        id="anthropic-claude-sonnet",
        name="Anthropic Claude Sonnet 4.5",
        tier=ProviderTier.PREMIUM,
        capabilities={
            Capability.TEXT_GENERATION, Capability.CHAT, Capability.CODE_GENERATION,
            Capability.SUMMARIZATION, Capability.FUNCTION_CALLING, Capability.REASONING,
            Capability.LONG_CONTEXT, Capability.STREAMING, Capability.JSON_MODE,
        },
        cost_model=CostModel(input_cost_per_mtok=3.00, output_cost_per_mtok=15.00),
        sla=SLAProfile(
            p50_latency_ms=900, p99_latency_ms=5000, availability=0.999,
            rate_limit_rpm=5000, rate_limit_tpm=800_000,
            max_context_tokens=200_000, max_output_tokens=8192,
        ),
        base_url="https://api.anthropic.com/v1",
        api_key_env="ANTHROPIC_API_KEY",
        region="us-east",
        weight=1.0,
    ),

    "anthropic-claude-haiku": Provider(
        id="anthropic-claude-haiku",
        name="Anthropic Claude Haiku",
        tier=ProviderTier.ECONOMY,
        capabilities={
            Capability.TEXT_GENERATION, Capability.CHAT, Capability.CODE_GENERATION,
            Capability.SUMMARIZATION, Capability.STREAMING, Capability.JSON_MODE,
        },
        cost_model=CostModel(input_cost_per_mtok=0.25, output_cost_per_mtok=1.25),
        sla=SLAProfile(
            p50_latency_ms=300, p99_latency_ms=1500, availability=0.999,
            rate_limit_rpm=10000, rate_limit_tpm=1_000_000,
            max_context_tokens=200_000, max_output_tokens=4096,
        ),
        base_url="https://api.anthropic.com/v1",
        api_key_env="ANTHROPIC_API_KEY",
        region="us-east",
        weight=0.7,
    ),

    # ── Google ───────────────────────────────────────────────────────────────
    "google-gemini-pro": Provider(
        id="google-gemini-pro",
        name="Google Gemini 2.0 Pro",
        tier=ProviderTier.PREMIUM,
        capabilities={
            Capability.TEXT_GENERATION, Capability.CHAT, Capability.CODE_GENERATION,
            Capability.SUMMARIZATION, Capability.FUNCTION_CALLING, Capability.IMAGE_UNDERSTANDING,
            Capability.REASONING, Capability.LONG_CONTEXT, Capability.STREAMING, Capability.JSON_MODE,
        },
        cost_model=CostModel(input_cost_per_mtok=3.50, output_cost_per_mtok=10.50),
        sla=SLAProfile(
            p50_latency_ms=700, p99_latency_ms=3500, availability=0.9995,
            rate_limit_rpm=10000, rate_limit_tpm=4_000_000,
            max_context_tokens=1_000_000, max_output_tokens=8192,
        ),
        base_url="https://generativelanguage.googleapis.com/v1beta",
        api_key_env="GOOGLE_AI_API_KEY",
        region="global",
        weight=0.9,
    ),

    "google-gemini-flash": Provider(
        id="google-gemini-flash",
        name="Google Gemini 2.0 Flash",
        tier=ProviderTier.STANDARD,
        capabilities={
            Capability.TEXT_GENERATION, Capability.CHAT, Capability.CODE_GENERATION,
            Capability.SUMMARIZATION, Capability.FUNCTION_CALLING, Capability.STREAMING,
            Capability.JSON_MODE, Capability.IMAGE_UNDERSTANDING,
        },
        cost_model=CostModel(input_cost_per_mtok=0.075, output_cost_per_mtok=0.30),
        sla=SLAProfile(
            p50_latency_ms=250, p99_latency_ms=1000, availability=0.9995,
            rate_limit_rpm=30000, rate_limit_tpm=15_000_000,
            max_context_tokens=1_000_000, max_output_tokens=8192,
        ),
        base_url="https://generativelanguage.googleapis.com/v1beta",
        api_key_env="GOOGLE_AI_API_KEY",
        region="global",
        weight=0.85,
    ),

    # ── Mistral ──────────────────────────────────────────────────────────────
    "mistral-large": Provider(
        id="mistral-large",
        name="Mistral Large 2",
        tier=ProviderTier.STANDARD,
        capabilities={
            Capability.TEXT_GENERATION, Capability.CHAT, Capability.CODE_GENERATION,
            Capability.SUMMARIZATION, Capability.FUNCTION_CALLING, Capability.STREAMING,
            Capability.JSON_MODE,
        },
        cost_model=CostModel(input_cost_per_mtok=3.00, output_cost_per_mtok=9.00),
        sla=SLAProfile(
            p50_latency_ms=600, p99_latency_ms=3000, availability=0.999,
            rate_limit_rpm=5000, rate_limit_tpm=500_000,
            max_context_tokens=128_000, max_output_tokens=4096,
        ),
        base_url="https://api.mistral.ai/v1",
        api_key_env="MISTRAL_API_KEY",
        region="eu-west",
        weight=0.7,
    ),

    "mistral-nemo": Provider(
        id="mistral-nemo",
        name="Mistral Nemo",
        tier=ProviderTier.ECONOMY,
        capabilities={
            Capability.TEXT_GENERATION, Capability.CHAT, Capability.CODE_GENERATION,
            Capability.SUMMARIZATION, Capability.STREAMING, Capability.JSON_MODE,
        },
        cost_model=CostModel(input_cost_per_mtok=0.15, output_cost_per_mtok=0.15),
        sla=SLAProfile(
            p50_latency_ms=350, p99_latency_ms=1500, availability=0.998,
            rate_limit_rpm=5000, rate_limit_tpm=200_000,
            max_context_tokens=128_000, max_output_tokens=4096,
        ),
        base_url="https://api.mistral.ai/v1",
        api_key_env="MISTRAL_API_KEY",
        region="eu-west",
        weight=0.5,
    ),

    # ── Groq (ultra-low latency) ─────────────────────────────────────────────
    "groq-llama-3": Provider(
        id="groq-llama-3",
        name="Groq Llama 3.3 70B",
        tier=ProviderTier.EDGE,
        capabilities={
            Capability.TEXT_GENERATION, Capability.CHAT, Capability.CODE_GENERATION,
            Capability.SUMMARIZATION, Capability.STREAMING,
        },
        cost_model=CostModel(input_cost_per_mtok=0.59, output_cost_per_mtok=0.79),
        sla=SLAProfile(
            p50_latency_ms=80, p99_latency_ms=500, availability=0.998,
            rate_limit_rpm=30, rate_limit_tpm=6000,
            max_context_tokens=128_000, max_output_tokens=8192,
        ),
        base_url="https://api.groq.com/openai/v1",
        api_key_env="GROQ_API_KEY",
        region="us-central",
        weight=0.6,
    ),

    # ── Cohere ───────────────────────────────────────────────────────────────
    "cohere-command-r-plus": Provider(
        id="cohere-command-r-plus",
        name="Cohere Command R+",
        tier=ProviderTier.STANDARD,
        capabilities={
            Capability.TEXT_GENERATION, Capability.CHAT, Capability.SUMMARIZATION,
            Capability.FUNCTION_CALLING, Capability.STREAMING, Capability.EMBEDDINGS,
        },
        cost_model=CostModel(input_cost_per_mtok=2.50, output_cost_per_mtok=10.00),
        sla=SLAProfile(
            p50_latency_ms=700, p99_latency_ms=3000, availability=0.999,
            rate_limit_rpm=10000, rate_limit_tpm=1_000_000,
            max_context_tokens=128_000, max_output_tokens=4096,
        ),
        base_url="https://api.cohere.com/v2",
        api_key_env="COHERE_API_KEY",
        region="global",
        weight=0.6,
    ),
}


def get_provider(provider_id: str) -> Optional[Provider]:
    return PROVIDER_REGISTRY.get(provider_id)


def list_providers(
    capability: Optional[Capability] = None,
    tier: Optional[ProviderTier] = None,
    enabled_only: bool = True,
) -> list[Provider]:
    result = list(PROVIDER_REGISTRY.values())
    if enabled_only:
        result = [p for p in result if p.enabled]
    if capability:
        result = [p for p in result if p.supports(capability)]
    if tier:
        result = [p for p in result if p.tier == tier]
    return result
