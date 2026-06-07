import os
import json
import random
import re
import httpx
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Optional
from groq import AsyncGroq
from openai import AsyncOpenAI
from config import MODEL_METRICS, W_LATENCY, W_COST, W_QUALITY
from schemas.llm import EnhancedPromptResponse, JudgeResponse
from services.costing import build_cost_breakdown
from prometheus_client import Counter

import asyncio
import logging
from observability.instruments import provider_span, record_routing_decision

logger = logging.getLogger(__name__)

# ── Shared HTTP client (module-level singleton) ────────────────────────────────
# Avoids creating a new connection pool per LLMService instance.
# Limits keep outbound connections bounded under high concurrency.
_shared_http_client: httpx.AsyncClient | None = None


def _get_shared_http_client() -> httpx.AsyncClient:
    """Return the module-level shared httpx client, creating it on first call."""
    global _shared_http_client
    if _shared_http_client is None or _shared_http_client.is_closed:
        from services.security.ssrf_protection import GovernedHTTPClientFactory
        _shared_http_client = GovernedHTTPClientFactory.create_async_client(
            timeout=httpx.Timeout(30.0, connect=5.0),
            limits=httpx.Limits(
                max_connections=int(os.getenv("HTTP_CLIENT_MAX_CONNECTIONS", "100")),
                max_keepalive_connections=int(os.getenv("HTTP_CLIENT_MAX_KEEPALIVE", "20")),
                keepalive_expiry=30,
            ),
            follow_redirects=False,
        )
    return _shared_http_client


async def close_shared_http_client() -> None:
    """Close the shared client on shutdown. Call from FastAPI lifespan."""
    global _shared_http_client
    if _shared_http_client and not _shared_http_client.is_closed:
        await _shared_http_client.aclose()
    _shared_http_client = None

# Maximum tokens we allow in LLM output before truncating (safety guard)
LLM_MAX_OUTPUT_TOKENS = int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "10000"))
LLM_FALLBACK_CACHE_TTL_SECONDS = int(os.getenv("LLM_FALLBACK_CACHE_TTL_SECONDS", "600"))
LLM_FALLBACK_CACHE_MAX_ENTRIES = int(os.getenv("LLM_FALLBACK_CACHE_MAX_ENTRIES", "256"))

# ── Tail-latency hedging constants ────────────────────────────
# HEDGE_RATIO: fraction of requests that fire a speculative second-provider call.
# Set to 0 to disable hedging entirely.
HEDGE_RATIO          = float(os.getenv("HEDGE_RATIO", "0.10"))   # 10 % of requests
HEDGE_TIMEOUT_FACTOR = float(os.getenv("HEDGE_TIMEOUT_FACTOR", "0.70"))  # fire at 70 % of p95

# Prometheus counter -- incremented every time a hedge call is fired
HEDGE_FIRED_TOTAL = Counter("hedge_fired_total", "Speculative hedge requests fired", ["primary_provider"])

# ── Concurrency limiters (lazy, per-event-loop) ───────────────
# Module-level asyncio.Semaphore objects break under Gunicorn --preload because
# all forked workers inherit the *same* semaphore. Instead we create them lazily,
# keyed by the id of the current running event loop.
import threading as _threading

_semaphore_lock = _threading.Lock()
_loop_semaphores: dict[int, asyncio.Semaphore] = {}
_loop_provider_semaphores: dict[int, dict[str, asyncio.Semaphore]] = {}

_GLOBAL_CONCURRENCY = int(os.getenv("LLM_GLOBAL_CONCURRENCY", "20"))
_PROVIDER_CONCURRENCY = {
    "groq": 16, "openai": 6, "claude": 4, "gemini": 6, "ollama": 4,
}


def _get_global_llm_semaphore() -> asyncio.Semaphore:
    loop_id = id(asyncio.get_event_loop())
    if loop_id not in _loop_semaphores:
        with _semaphore_lock:
            if loop_id not in _loop_semaphores:
                _loop_semaphores[loop_id] = asyncio.Semaphore(_GLOBAL_CONCURRENCY)
    return _loop_semaphores[loop_id]


def _get_provider_semaphore(provider: str) -> asyncio.Semaphore:
    loop_id = id(asyncio.get_event_loop())
    if loop_id not in _loop_provider_semaphores:
        with _semaphore_lock:
            if loop_id not in _loop_provider_semaphores:
                _loop_provider_semaphores[loop_id] = {
                    p: asyncio.Semaphore(c) for p, c in _PROVIDER_CONCURRENCY.items()
                }
    return _loop_provider_semaphores[loop_id].get(provider, asyncio.Semaphore(4))

import time


@dataclass(frozen=True)
class LLMUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class LLMCallResult:
    provider: str
    model: str
    content: str
    usage: LLMUsage
    latency_ms: int
    cost: dict[str, Any]

class LLMService:
    def __init__(self):
        self.groq_client = None
        self.openai_client = None
        from services.model_gateway import get_model_gateway

        self.model_gateway = get_model_gateway()
        # Use module-level shared client -- avoids per-instance TCP connection pool
        self.http_client = _get_shared_http_client()

        # EWMA-based per-provider p95 latency tracker (milliseconds).
        # Seeded with a conservative 3 000 ms so the first hedge fires late
        # rather than too aggressively.
        self._p95_latency_store: dict[str, float] = {}
        self._fallback_cache: OrderedDict[str, tuple[float, LLMCallResult]] = OrderedDict()
        self._fallback_cache_lock = _threading.Lock()

        # Initialize Groq if a real API key is available
        groq_key = os.getenv("GROQ_API_KEY", "")
        _is_real_groq = groq_key and not groq_key.startswith("your_") and len(groq_key) > 20
        if _is_real_groq:
            self.groq_client = AsyncGroq(api_key=groq_key)

        # Initialize OpenAI if a real API key is available
        openai_key = os.getenv("OPENAI_API_KEY", "")
        _is_real_key = openai_key and not openai_key.startswith("your_") and len(openai_key) > 20
        if _is_real_key:
            self.openai_client = AsyncOpenAI(api_key=openai_key)

    async def close(self):
        # Do not close the shared client here -- it is closed via close_shared_http_client()
        # called from the FastAPI lifespan shutdown.
        pass

    def is_groq_available(self) -> bool:
        return self.groq_client is not None

    def is_openai_available(self) -> bool:
        return self.openai_client is not None

    def is_claude_available(self) -> bool:
        key = os.getenv("ANTHROPIC_API_KEY", "")
        return bool(key and not key.startswith("your_") and len(key) > 20)

    def is_gemini_available(self) -> bool:
        key = os.getenv("GEMINI_API_KEY", "")
        return bool(key and not key.startswith("your_") and len(key) > 20)

    def is_ollama_available(self) -> bool:
        return bool(os.getenv("OLLAMA_BASE_URL")) and os.getenv("OLLAMA_BASE_URL") != "http://localhost:11434"

    async def call(
        self,
        *,
        system: Optional[str] = None,
        user_message: Optional[str] = None,
        messages: Optional[list[dict[str, str]]] = None,
        model: str,
        provider: str,
        max_tokens: int = 1024,
        temperature: float = 0.2,
        timeout_seconds: float = 30.0,
        max_retries: int = 1,
        fallback_providers: Optional[list[str]] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        gateway_messages = list(messages or [])
        if not gateway_messages:
            if system:
                gateway_messages.append({"role": "system", "content": system})
            if user_message:
                gateway_messages.append({"role": "user", "content": user_message})

        try:
            record_routing_decision(provider, model, "gateway_call", fallback=bool(fallback_providers), margin_pct=0.0)
        except Exception:
            pass

        async with provider_span(provider, model, routing_mode="gateway", request_id=str((metadata or {}).get("request_id") or "")):
            response = await self.model_gateway.call(
                {
                    "messages": gateway_messages,
                    "model": model,
                    "provider": provider,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                    "timeout_seconds": timeout_seconds,
                    "max_retries": max_retries,
                    "fallback_providers": fallback_providers or [],
                    "metadata": metadata or {},
                }
            )
        return {
            "response": response.content,
            "content": response.content,
            "provider": response.provider,
            "model": response.model,
            "tokens_in": response.usage.prompt_tokens,
            "tokens_out": response.usage.completion_tokens,
            "total_tokens": response.usage.total_tokens,
            "cost_usd": float(response.cost.get("cost_usd") or 0.0),
            "latency_ms": response.latency_ms,
            "request_id": response.request_id,
            "finish_reason": response.finish_reason,
            "attempts": [
                {
                    "provider": attempt.provider,
                    "model": attempt.model,
                    "attempt": attempt.attempt,
                    "latency_ms": attempt.latency_ms,
                    "success": attempt.success,
                    "error_type": attempt.error_type,
                    "error_message": attempt.error_message,
                }
                for attempt in response.attempts
            ],
        }

    async def chat(
        self,
        *,
        system_prompt: Optional[str] = None,
        user_message: Optional[str] = None,
        model: str = "gpt-4o-mini",
        max_tokens: int = 1024,
        temperature: float = 0.2,
        provider: Optional[str] = None,
    ) -> str:
        """Compatibility wrapper for LLM judge calls in measured_eval.py."""
        if not provider:
            provider = "openai"
            m_lower = model.lower()
            if "llama" in m_lower or "mixtral" in m_lower or "groq" in m_lower:
                provider = "groq"
            elif "claude" in m_lower or "anthropic" in m_lower:
                provider = "claude"
            elif "gemini" in m_lower:
                provider = "gemini"

        result = await self.call(
            system=system_prompt,
            user_message=user_message,
            model=model,
            provider=provider,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        return result.get("content", "")

    async def call_provider(
        self,
        *,
        provider: str,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int = 1024,
        temperature: float = 0.2,
        timeout_seconds: float = 30.0,
        max_retries: int = 1,
        fallback_providers: Optional[list[str]] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        return await self.call(
            messages=messages,
            model=model,
            provider=provider,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            fallback_providers=fallback_providers,
            metadata=metadata,
        )

    async def enhance_prompt_detailed(self, request_data: dict, analysis_data: dict, base_prompt: str, provider: str = "groq", model: Optional[str] = None, fallback: bool = True) -> Any:
        """Compatibility wrapper used by the main pipeline to make enhancement calls observable."""
        selected_model = model or request_data.get("model_name") or os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
        messages = self._build_enhancement_messages(request_data, analysis_data, base_prompt)
        response = await self.call(
            messages=messages,
            model=selected_model,
            provider=provider,
            max_tokens=int(request_data.get("max_tokens") or 1024),
            temperature=float(request_data.get("temperature") or 0.2),
            timeout_seconds=float(request_data.get("timeout_seconds") or 30.0),
            max_retries=int(request_data.get("max_retries") or 1),
            fallback_providers=["openai", "claude"] if fallback else [],
            metadata={
                "request_id": request_data.get("request_id") or request_data.get("trace_id") or "",
                "tenant_id": request_data.get("organization_id") or request_data.get("tenant_id") or "",
            },
        )
        return type("EnhancementResult", (), {
            "content": response.get("content", ""),
            "provider": response.get("provider", provider),
            "model": response.get("model", selected_model),
            "usage": type("Usage", (), {
                "prompt_tokens": response.get("tokens_in", 0),
                "completion_tokens": response.get("tokens_out", 0),
                "total_tokens": response.get("total_tokens", 0),
            })(),
            "latency_ms": response.get("latency_ms", 0),
            "cost": {"cost_usd": response.get("cost_usd", 0.0)},
            "request_id": response.get("request_id"),
            "finish_reason": response.get("finish_reason"),
            "attempts": [type("Attempt", (), attempt)() for attempt in response.get("attempts", [])],
        })()

    def _canonical_provider_name(self, provider: Optional[str]) -> str:
        aliases = {
            "anthropic": "claude",
            "claude": "claude",
            "google": "gemini",
            "gemini": "gemini",
            "openai": "openai",
            "groq": "groq",
            "ollama": "ollama",
        }
        return aliases.get((provider or "").strip().lower(), (provider or "").strip().lower())

    def _enhance_instruction(self, target_mode: str = "architect") -> str:
        if target_mode == "fast":
            return (
                "You are an AI Prompt Optimizer designed to quickly make user inputs actionable.\n\n"
                "### FAST MODE STRUCTURE:\n"
                "1) Role: Give the AI a clear, simple persona.\n"
                "2) Objective: Clarify what the user wants in a direct sentence.\n"
                "3) Step-by-Step Instructions: Break the vaguely phrased request into 3-4 bullet points.\n"
                "4) Output Format: Tell the AI exactly how to present the result (e.g. list, table, essay).\n\n"
                "### FINAL CONSTRAINTS:\n"
                "- Optimize for SPEED and simplicity. Do not overcomplicate.\n"
                "- RETURN only the final rewritten prompt text. NO markdown fences."
            )
        elif target_mode == "smart":
            return (
                "You are an AI Strategy Assistant improving an intermediate prompt.\n\n"
                "### SMART MODE STRUCTURE:\n"
                "1) Role: Advanced expert persona.\n"
                "2) Objective: Clear, outcome-focused goal.\n"
                "3) Missing Constraints: Add explicit rules that the user forgot to mention (e.g., tone, limits).\n"
                "4) Audience: Define who this output is specifically for.\n"
                "5) Output Format: Specific structure requirement.\n\n"
                "### FINAL CONSTRAINTS:\n"
                "- Focus on adding clarity and missing context.\n"
                "- RETURN only the final rewritten prompt text. NO markdown fences."
            )
        elif target_mode == "pro":
            return (
                "You are a Senior Prompt Architect building an advanced prompt.\n\n"
                "### PRO MODE STRUCTURE:\n"
                "1) Role: Senior context-aware persona.\n"
                "2) Objective: Measurable goal.\n"
                "3) Context & Nuance: High-fidelity background information.\n"
                "4) Constraints (Hard Rules): Non-negotiable rules.\n"
                "5) Assumptions to Decisions: Explicit list of assumptions made.\n"
                "6) Quality Metrics: Bullet points defining what makes a 'good' answer.\n"
                "7) Output format: Specific data structure (e.g., Markdown table).\n\n"
                "### FINAL CONSTRAINTS:\n"
                "- Add measurable metrics and strict constraints.\n"
                "- RETURN only the final rewritten prompt text. NO markdown fences."
            )
        
        # Default fallback is 'architect'
        return (
            "You are a Principal Systems Engineer and AI Governance Lead. Your goal is to transform a user's rough intent into a 'Staff/Principal Level' (L7+) system specification prompt.\n\n"
            "### INTENT RESOLUTION (CRITICAL):\n"
            "- If the 'base_prompt' is semantically unresolvable, too short (e.g. 'How c', 'Go', 'Test'), or contains total gibberish, DO NOT return a structured prompt.\n"
            "- Instead, RETURN ONLY a JSON object: {\"status\": \"needs_clarification\", \"reason\": \"<Brief reason why intent is unresolvable>\", \"questions\": [\"Question 1\", \"Question 2\"]}.\n"
            "- If the intent is clear enough to ARCHITECT, follow the section structure below.\n\n"
            "### PRINCIPAL-LEVEL REASONING PRINCIPLES:\n"
            "1. **Ambiguity Elimination**: Define strict boundaries. What is *not* in scope is as important as what is.\n"
            "2. **Deterministic Logic**: Replace vague adjectives with logical rubrics and algorithmic flows.\n"
            "3. **Modular Decomposition**: Break the request into isolated system components.\n\n"
            "### PRINCIPAL STRUCTURE (MANDATORY):\n"
            "1) Role: Principal-level persona.\n"
            "2) Objective: Zero-ambiguity statement.\n"
            "3) Scope Boundaries (In-Scope/Out-of-Scope).\n"
            "4) System Component Decomposition.\n"
            "5) Deterministic Logic Flow.\n"
            "6) Trade-offs (Non-Negotiable).\n"
            "7) Success Metrics & Verification.\n\n"
            "### FINAL CONSTRAINTS:\n"
            "- RETURN ONLY the prompt text OR the JSON clarification object.\n"
            "- NO markdown fences. NO filler."
        )

    def _build_enhancement_payload(self, request_data: dict, analysis_data: dict, base_prompt: str) -> str:
        payload = {
            "request": request_data,
            "analysis": analysis_data,
            "base_prompt": base_prompt,
            "principal_sections": [
                "Scope Boundaries",
                "System Component Decomposition",
                "Deterministic Logic Flow",
                "Trade-offs",
                "Output Architecture",
                "Success Metrics",
            ],
            "structural_rules": [
                "Define explicit Out-of-Scope boundaries",
                "Break concepts into functional system components",
                "Provide deterministic step-by-step logic",
            ],
        }

        return json.dumps(payload, ensure_ascii=True, separators=(",", ":"))

    def _build_fallback_cache_key(
        self,
        request_data: dict,
        analysis_data: dict,
        base_prompt: str,
        mode: str,
        model: Optional[str],
    ) -> str:
        import hashlib

        payload = {
            "analysis": analysis_data,
            "base_prompt": base_prompt,
            "mode": mode,
            "model": model or request_data.get("model_name") or os.getenv("DEFAULT_MODEL", "llama-3.3-70b-versatile"),
            "raw_prompt": request_data.get("raw_prompt", ""),
            "target_mode": request_data.get("target_mode", "auto"),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def _store_fallback_result(self, cache_key: str, result: LLMCallResult) -> None:
        now = time.monotonic()
        with self._fallback_cache_lock:
            self._fallback_cache[cache_key] = (now, result)
            self._fallback_cache.move_to_end(cache_key)
            while len(self._fallback_cache) > LLM_FALLBACK_CACHE_MAX_ENTRIES:
                self._fallback_cache.popitem(last=False)

    def _get_cached_fallback_result(self, cache_key: str) -> Optional[LLMCallResult]:
        now = time.monotonic()
        with self._fallback_cache_lock:
            cached = self._fallback_cache.get(cache_key)
            if not cached:
                return None
            stored_at, result = cached
            if (now - stored_at) > LLM_FALLBACK_CACHE_TTL_SECONDS:
                self._fallback_cache.pop(cache_key, None)
                return None
            self._fallback_cache.move_to_end(cache_key)
            return result

    def _build_enhancement_messages(self, request_data: dict, analysis_data: dict, base_prompt: str) -> list[dict[str, str]]:
        target_mode = request_data.get("target_mode", "auto")
        if target_mode == "auto":
            complexity = analysis_data.get("complexity_level", "basic")
            target_mode = {
                "basic": "smart",
                "intermediate": "pro",
                "advanced": "architect",
                "expert": "architect",
            }.get(complexity, "architect")

        instruction = self._enhance_instruction(target_mode)
        payload_text = self._build_enhancement_payload(request_data, analysis_data, base_prompt)
        return [
            {"role": "system", "content": instruction},
            {"role": "user", "content": payload_text},
        ]

    def _normalize_enhancement_output(self, content: str) -> str:
        text = (content or "").strip()
        if not text:
            return ""
        if text.startswith("{"):
            try:
                parsed = EnhancedPromptResponse.model_validate_json(text)
                if parsed.status == "needs_clarification":
                    return json.dumps(parsed.model_dump())
                return parsed.content
            except Exception:
                return text
        return text

    def _supports_gateway_provider(self, provider: str) -> bool:
        return self._canonical_provider_name(provider) in {"openai", "groq", "claude"}

    def _extract_json_object(self, text: str) -> Optional[dict]:
        if not text:
            return None
        content = text.strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*", "", content)
            content = re.sub(r"\s*```$", "", content)
            content = content.strip()

        try:
            parsed = json.loads(content)
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            pass

        match = re.search(r"\{.*\}", content, flags=re.DOTALL)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None

    async def enhance_prompt_with_groq(self, request_data: dict, analysis_data: dict, base_prompt: str) -> Optional[str]:
        return await self.enhance_prompt(
            request_data,
            analysis_data,
            base_prompt,
            provider="groq",
            model=request_data.get("model_name") or os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
            fallback=False,
        )

    async def enhance_prompt_stream(self, request_data: dict, analysis_data: dict, base_prompt: str, provider: str = "groq", model: Optional[str] = None):
        """Streaming async generator for LLM enhancement."""
        target_mode = request_data.get("target_mode", "auto")
        if target_mode == "auto":
            target_mode = "architect"
            
        instruction = self._enhance_instruction(target_mode)
        payload_text = self._build_enhancement_payload(request_data, analysis_data, base_prompt)
        
        # Adaptive token allocation
        input_words = len(base_prompt.split())
        if input_words < 50:
            adaptive_limit = min(200, input_words * 4 + 100)
        elif input_words < 200:
            adaptive_limit = min(500, input_words * 3 + 200)
        else:
            adaptive_limit = min(900, input_words * 2 + 300)

        # Circuit-breaker aware streaming fallback
        from services.circuit_breaker import get_circuit_breaker

        async with _get_global_llm_semaphore():
            if self.groq_client:
                groq_model_name = model or os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
                try:
                    groq_cb = get_circuit_breaker("groq", model=groq_model_name)
                except TypeError:
                    groq_cb = get_circuit_breaker("groq")
            else:
                groq_cb = None

            if self.openai_client:
                openai_model_name = model or request_data.get("model_name") or os.getenv("OPENAI_MODEL", "gpt-4")
                try:
                    openai_cb = get_circuit_breaker("openai", model=openai_model_name)
                except TypeError:
                    openai_cb = get_circuit_breaker("openai")
            else:
                openai_cb = None

            if self.groq_client and groq_cb and await groq_cb.can_request():
                try:
                    model_name = groq_model_name
                    async with _get_provider_semaphore("groq"):
                        response = await self.groq_client.chat.completions.create(
                            model=model_name,
                            messages=[
                                {"role": "system", "content": instruction},
                                {"role": "user", "content": payload_text},
                            ],
                            max_tokens=adaptive_limit,
                            temperature=0.1,
                            stream=True
                        )
                    await groq_cb.record_success()
                    async for chunk in response:
                        delta = chunk.choices[0].delta.content
                        if delta:
                            yield delta
                    return
                except Exception as e:
                    await groq_cb.record_failure()
                    logger.warning("STREAM_FAILURE: Groq failed: %s", e)
            elif self.groq_client and groq_cb and not await groq_cb.can_request():
                logger.info("CIRCUIT_BREAKER_OPEN: Skipping streaming via Groq")

            if self.openai_client and openai_cb and await openai_cb.can_request():
                try:
                    model_name = openai_model_name
                    async with _get_provider_semaphore("openai"):
                        response = await self.openai_client.chat.completions.create(
                            model=model_name,
                            messages=[
                                {"role": "system", "content": instruction},
                                {"role": "user", "content": payload_text},
                            ],
                            max_tokens=adaptive_limit,
                            temperature=0.1,
                            stream=True
                        )
                    await openai_cb.record_success()
                    async for chunk in response:
                        delta = chunk.choices[0].delta.content
                        if delta:
                            yield delta
                    return
                except Exception as e:
                    await openai_cb.record_failure()
                    logger.warning("STREAM_FAILURE: OpenAI failed: %s", e)
            elif self.openai_client and openai_cb and not await openai_cb.can_request():
                logger.info("CIRCUIT_BREAKER_OPEN: Skipping streaming via OpenAI")

            yield "LLM Service unavailable. Please check provider API keys or wait for an active circuit to recover."

    async def enhance_prompt_with_openai(self, request_data: dict, analysis_data: dict, base_prompt: str) -> Optional[str]:
        return await self.enhance_prompt(
            request_data,
            analysis_data,
            base_prompt,
            provider="openai",
            model=request_data.get("model_name") or os.getenv("OPENAI_MODEL", "gpt-4"),
            fallback=False,
        )

    async def enhance_prompt_with_claude(self, request_data: dict, analysis_data: dict, base_prompt: str) -> Optional[str]:
        return await self.enhance_prompt(
            request_data,
            analysis_data,
            base_prompt,
            provider="claude",
            model=request_data.get("model_name") or os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-20241022"),
            fallback=False,
        )

    async def enhance_prompt_with_gemini(self, request_data: dict, analysis_data: dict, base_prompt: str) -> Optional[str]:
        """Gemini adapter for normalized provider support."""
        if not self.is_gemini_available():
            return None
            
        target_mode = request_data.get("target_mode", "auto")
        if target_mode == "auto":
            complexity = analysis_data.get("complexity_level", "basic")
            target_mode = {
                "basic": "smart",
                "intermediate": "pro",
                "advanced": "architect",
                "expert": "architect"
            }.get(complexity, "architect")

        try:
            instruction = self._enhance_instruction(target_mode)
            payload_text = self._build_enhancement_payload(request_data, analysis_data, base_prompt)
            api_key = os.getenv("GEMINI_API_KEY")
            model = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
            body = {
                "contents": [
                    {"parts": [{"text": f"{instruction}\n\n{payload_text}"}]}
                ]
            }
            resp = await self.http_client.post(url, json=body, headers=headers)
            if resp.status_code >= 300:
                return None
            data = resp.json()
            candidates = data.get("candidates", [])
            if not candidates:
                return None
            parts = candidates[0].get("content", {}).get("parts", [])
            if not parts:
                return None
            return (parts[0].get("text") or "").strip() or None
        except Exception:
            return None

    async def enhance_prompt_with_ollama(self, request_data: dict, analysis_data: dict, base_prompt: str) -> Optional[str]:
        """Ollama adapter for normalized provider support."""
        if not self.is_ollama_available():
            return None
            
        target_mode = request_data.get("target_mode", "auto")
        if target_mode == "auto":
            complexity = analysis_data.get("complexity_level", "basic")
            target_mode = {
                "basic": "smart",
                "intermediate": "pro",
                "advanced": "architect",
                "expert": "architect"
            }.get(complexity, "architect")

        try:
            instruction = self._enhance_instruction(target_mode)
            payload_text = self._build_enhancement_payload(request_data, analysis_data, base_prompt)
            base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
            model = os.getenv("OLLAMA_MODEL", "llama3.1")
            body = {"model": model, "prompt": f"{instruction}\n\n{payload_text}", "stream": False}
            resp = await self.http_client.post(f"{base_url}/api/generate", json=body)
            if resp.status_code >= 300:
                return None
            return (resp.json().get("response") or "").strip() or None
        except Exception:
            return None

    def calculate_routing_score(self, model_id: str) -> float:
        """
        Explicit Routing Formula:
        score = (latency_weight * (baseline_latency / max_latency)) 
              + (cost_weight * (baseline_cost / max_cost)) 
              + (quality_weight * (1 - (model_score / 10)))
        
        Select model with LOWEST score.
        """
        metrics = MODEL_METRICS.get(model_id)
        if not metrics:
            return 999.0  # Penalize unknown models
            
        # Normalization constants (approximate max values to keep scores 0-1)
        MAX_LATENCY = 10000.0
        MAX_COST = 60.0 # GPT-4-32k tier
        
        l_score = (metrics["latency"] / MAX_LATENCY) * W_LATENCY
        c_score = (metrics["cost"] / MAX_COST) * W_COST
        q_score = (1 - (metrics["quality"] / 10.0)) * W_QUALITY
        
        return l_score + c_score + q_score

    def get_routing_order(self, preferred_provider: str = None) -> list[str]:
        """
        Calculates scores for all available models and returns provider list
        sorted by the best available model score.
        """
        available_models = []
        for mid, mdata in MODEL_METRICS.items():
            provider = self._canonical_provider_name(mdata["provider"])
            is_avail = False
            if provider == "groq": is_avail = self.is_groq_available()
            elif provider == "openai": is_avail = self.is_openai_available()
            elif provider == "claude": is_avail = self.is_claude_available()
            elif provider == "gemini": is_avail = self.is_gemini_available()
            elif provider == "ollama": is_avail = self.is_ollama_available()
             
            if is_avail:
                score = self.calculate_routing_score(mid)
                available_models.append((provider, score))
        
        # Sort by score ascending (lowest score wins)
        available_models.sort(key=lambda x: x[1])
        
        unique_providers = []
        for p, s in available_models:
            if p not in unique_providers:
                unique_providers.append(p)

        preferred = self._canonical_provider_name(preferred_provider)
        if preferred:
            if preferred in unique_providers:
                unique_providers = [preferred] + [provider for provider in unique_providers if provider != preferred]
            elif (
                (preferred == "groq" and self.is_groq_available())
                or (preferred == "openai" and self.is_openai_available())
                or (preferred == "claude" and self.is_claude_available())
                or (preferred == "gemini" and self.is_gemini_available())
                or (preferred == "ollama" and self.is_ollama_available())
            ):
                unique_providers.insert(0, preferred)
         
        return unique_providers

    def _provider_quality_cost(self, provider: str) -> tuple[float, float]:
        quality = 0.0
        cost = 999.0
        for _, mdata in MODEL_METRICS.items():
            p = self._canonical_provider_name(mdata.get("provider"))
            if p != provider:
                continue
            q = float(mdata.get("quality") or 0.0)
            c = float(mdata.get("cost") or 999.0)
            quality = max(quality, q)
            cost = min(cost, c)
        return quality, cost

    def _is_fallback_allowed(self, primary: str, candidate: str, mode: str) -> bool:
        if candidate == primary:
            return True
        p_quality, p_cost = self._provider_quality_cost(primary)
        c_quality, c_cost = self._provider_quality_cost(candidate)

        quality_drop = max(0.0, p_quality - c_quality)
        mode = (mode or "architect").lower()

        # Quality guardrail: never fallback blindly to significantly weaker models.
        if mode == "architect":
            return quality_drop <= 0.75
        if mode == "fast":
            return quality_drop <= 1.50 and c_cost <= (p_cost * 1.25)
        return quality_drop <= 1.25

    def _resolve_mode(self, request_data: dict, analysis_data: dict) -> str:
        mode = (request_data.get("target_mode") or "auto").lower()
        if mode != "auto":
            return mode
        complexity = (analysis_data.get("complexity_level") or "basic").lower()
        return {
            "basic": "fast",
            "intermediate": "smart",
            "advanced": "architect",
            "expert": "architect",
        }.get(complexity, "architect")

    def _sanitize_input(self, text: str) -> str:
        """Security Mechanic: Input validation and system prompt isolation."""
        # Strip common injection markers
        markers = ["<|im_start|>", "<|im_end|>", "[INST]", "[/INST]", "<<SYS>>", "<</SYS>>"]
        sanitized = text
        for m in markers:
            sanitized = sanitized.replace(m, "[REDACTED]")
        return sanitized[:10000]

    def _sanitize_response(self, text: str) -> str:
        """Security Mechanic: Response filtering to scrub PII."""
        # Simple regex for potential API keys / secrets
        key_pattern = r'(gsk_[a-zA-Z0-9]{32,}|sk-[a-zA-Z0-9]{32,})'
        text = re.sub(key_pattern, "[REDACTED_SECRET]", text)
        email_pattern = r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+'
        return re.sub(email_pattern, "[REDACTED_EMAIL]", text)

    def _provider_semaphore(self, provider: str):
        return _get_provider_semaphore((provider or "").lower())

    def _usage_from_openai_compatible(self, response: Any) -> LLMUsage:
        usage = getattr(response, "usage", None)
        if not usage:
            return LLMUsage()
        if isinstance(usage, dict):
            prompt = int(usage.get("prompt_tokens") or 0)
            completion = int(usage.get("completion_tokens") or 0)
            total = int(usage.get("total_tokens") or (prompt + completion))
            return LLMUsage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)
        prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion = int(getattr(usage, "completion_tokens", 0) or 0)
        total = int(getattr(usage, "total_tokens", 0) or (prompt + completion))
        return LLMUsage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)

    def _usage_from_anthropic_json(self, data: dict) -> LLMUsage:
        usage = data.get("usage") or {}
        if not isinstance(usage, dict):
            return LLMUsage()
        prompt = int(usage.get("input_tokens") or 0)
        completion = int(usage.get("output_tokens") or 0)
        total = int(usage.get("total_tokens") or (prompt + completion))
        return LLMUsage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)

    def _usage_from_gemini_json(self, data: dict) -> LLMUsage:
        usage = data.get("usageMetadata") or {}
        if not isinstance(usage, dict):
            return LLMUsage()
        prompt = int(usage.get("promptTokenCount") or 0)
        completion = int(usage.get("candidatesTokenCount") or 0)
        total = int(usage.get("totalTokenCount") or (prompt + completion))
        return LLMUsage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)

    def _usage_from_ollama_json(self, data: dict) -> LLMUsage:
        prompt = int(data.get("prompt_eval_count") or 0)
        completion = int(data.get("eval_count") or 0)
        total = int(data.get("total_duration") or 0)
        # Ollama doesn't expose total tokens in this endpoint; keep it consistent.
        return LLMUsage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=(prompt + completion))

    async def enhance_prompt_detailed(
        self,
        request_data: dict,
        analysis_data: dict,
        base_prompt: str,
        provider: str = "groq",
        model: Optional[str] = None,
        fallback: bool = True,
    ) -> Optional[LLMCallResult]:
        """Enhance a prompt and return provider/model/usage/cost for accounting."""
        # Security: Sanitize all inputs
        request_data["raw_prompt"] = self._sanitize_input(request_data.get("raw_prompt", ""))
        base_prompt = self._sanitize_input(base_prompt)

        messages = self._build_enhancement_messages(request_data, analysis_data, base_prompt)
        preferred_provider = self._canonical_provider_name(provider)
        mode = self._resolve_mode(request_data, analysis_data)
        cache_key = self._build_fallback_cache_key(request_data, analysis_data, base_prompt, mode, model)
        provider_map = {
            "groq": self._enhance_prompt_with_groq_detailed,
            "openai": self._enhance_prompt_with_openai_detailed,
            "claude": self._enhance_prompt_with_claude_detailed,
            "gemini": self._enhance_prompt_with_gemini_detailed,
            "ollama": self._enhance_prompt_with_ollama_detailed,
        }
        if not self._supports_gateway_provider(preferred_provider):
            handler = provider_map.get(preferred_provider)
            if not handler:
                return None
            try:
                result = await handler(request_data, analysis_data, base_prompt, model=model)
                if result and result.content:
                    detailed_result = LLMCallResult(
                        provider=result.provider,
                        model=result.model,
                        content=self._sanitize_response(self._normalize_enhancement_output(result.content)),
                        usage=result.usage,
                        latency_ms=result.latency_ms,
                        cost=result.cost,
                    )
                    self._store_fallback_result(cache_key, detailed_result)
                    return detailed_result
            except Exception as exc:
                logger.warning("Legacy enhancement path failed for %s: %s", preferred_provider, exc)
            cached_result = self._get_cached_fallback_result(cache_key)
            return cached_result if fallback and cached_result else None
        routing_order = self.get_routing_order(preferred_provider) if fallback else [preferred_provider]
        candidate_providers = [p for p in routing_order if self._supports_gateway_provider(p)]
        primary_provider = candidate_providers[0] if candidate_providers else preferred_provider

        candidate_providers = [
            p for p in candidate_providers if self._is_fallback_allowed(primary_provider, p, mode)
        ]
        if primary_provider and primary_provider not in candidate_providers:
            candidate_providers.insert(0, primary_provider)

        if not candidate_providers:
            return None

        primary_model = model or request_data.get("model_name") or os.getenv("DEFAULT_MODEL", "llama-3.3-70b-versatile")
        fallback_providers = [p for p in candidate_providers if p != primary_provider]
        gateway_retries = 1 if mode == "architect" else 0

        try:
            result = await self.model_gateway.call(
                {
                    "messages": messages,
                    "model": primary_model,
                    "provider": primary_provider,
                    "max_tokens": 1200 if mode == "architect" else 1000,
                    "temperature": 0.1,
                    "timeout_seconds": 30.0,
                    "max_retries": gateway_retries,
                    "fallback_providers": fallback_providers,
                    "metadata": {
                        "path": "enhance_prompt",
                        "mode": mode,
                    },
                }
            )
            self._update_p95(result.provider, result.latency_ms)
            normalized_content = self._normalize_enhancement_output(result.content)
            detailed_result = LLMCallResult(
                provider=result.provider,
                model=result.model,
                content=self._sanitize_response(normalized_content),
                usage=LLMUsage(
                    prompt_tokens=result.usage.prompt_tokens,
                    completion_tokens=result.usage.completion_tokens,
                    total_tokens=result.usage.total_tokens,
                ),
                latency_ms=result.latency_ms,
                cost=result.cost,
            )
            self._store_fallback_result(cache_key, detailed_result)
            return detailed_result
        except Exception as exc:
            logger.warning("Gateway enhancement failed for provider=%s: %s", primary_provider, exc)
            # Fall through to the legacy provider loop below. If that still fails,
            # the bounded cache will be used as the last fallback.
            pass

        # Architect mode retries primary once before fallback.
        if mode == "architect":
            attempt_plan = [primary_provider, primary_provider] + [p for p in candidate_providers if p != primary_provider]
        # Fast mode falls back immediately after first failure.
        elif mode == "fast":
            attempt_plan = candidate_providers
        else:
            attempt_plan = candidate_providers

        for current_provider in attempt_plan:
            handler = provider_map.get(current_provider)
            if not handler:
                continue

            # ── Redis-backed circuit breaker ──────────────────────
            from services.circuit_breaker import get_circuit_breaker

            model_key = str(model or request_data.get("model_name") or "default")
            try:
                redis_cb = get_circuit_breaker(current_provider, model=model_key)
            except TypeError:
                redis_cb = get_circuit_breaker(current_provider)
            if not await redis_cb.can_request():
                import logging as _logging
                _logging.getLogger(__name__).info(
                    "CIRCUIT_BREAKER_OPEN: Skipping %s", current_provider
                )
                continue

            try:
                start_p = time.perf_counter()
                async with _get_global_llm_semaphore():
                    async with _get_provider_semaphore(current_provider):
                        result = await handler(request_data, analysis_data, base_prompt, model=model)
                duration_p = time.perf_counter() - start_p
                latency_ms = int(duration_p * 1000)

                await redis_cb.record_success()
                self._update_p95(current_provider, latency_ms)

                import logging as _logging
                _logging.getLogger(__name__).info(
                    "ROUTING_SUCCESS: provider=%s latency_ms=%d", current_provider, latency_ms
                )
                if result and result.content:
                    sanitized = self._sanitize_response(result.content)
                    return LLMCallResult(
                        provider=result.provider,
                        model=result.model,
                        content=sanitized,
                        usage=result.usage,
                        latency_ms=latency_ms,
                        cost=result.cost,
                    )
            except Exception as exc:
                await redis_cb.record_failure()
                import logging as _logging
                _logging.getLogger(__name__).warning(
                    "ROUTING_FAILURE: provider=%s error=%s", current_provider, exc
                )
                continue

        cached_result = self._get_cached_fallback_result(cache_key)
        return cached_result if fallback and cached_result else None

    async def enhance_prompt(
        self,
        request_data: dict,
        analysis_data: dict,
        base_prompt: str,
        provider: str = "groq",
        model: Optional[str] = None,
        fallback: bool = True,
    ) -> Optional[str]:
        detailed = await self.enhance_prompt_detailed(
            request_data,
            analysis_data,
            base_prompt,
            provider=provider,
            model=model,
            fallback=fallback,
        )
        return detailed.content if detailed else None

    # ── EWMA p95 helpers ─────────────────────────────────────────

    def _update_p95(self, provider: str, latency_ms: int) -> None:
        """Update the per-provider EWMA p95 estimate (α=0.10 ≈ 10-sample window)."""
        prev = self._p95_latency_store.get(provider, 3000.0)
        self._p95_latency_store[provider] = prev * 0.90 + latency_ms * 0.10

    def get_p95(self, provider: str) -> float:
        """Return the current EWMA p95 estimate for *provider* in milliseconds."""
        return self._p95_latency_store.get(provider, 3000.0)

    # ── Speculative hedging ───────────────────────────────────────

    async def hedge_enhance_prompt(
        self,
        request_data: dict,
        analysis_data: dict,
        base_prompt: str,
        provider: str = "groq",
        model: Optional[str] = None,
    ) -> Optional[str]:
        """
        Speculative execution / tail-latency hedging.

        1. Fires the primary provider call immediately.
        2. If it hasn't returned within `p95 × HEDGE_TIMEOUT_FACTOR` seconds
           AND random() < HEDGE_RATIO, fires a second call on the next-best provider.
        3. Returns whichever completes first; cancels the loser.

        Hedge fires are counted in the HEDGE_FIRED_TOTAL Prometheus counter.
        """
        preferred = self._canonical_provider_name(provider)
        routing_order = self.get_routing_order(preferred)

        # Primary call always runs
        primary_task = asyncio.create_task(
            self.enhance_prompt_detailed(
                request_data, analysis_data, base_prompt,
                provider=preferred, model=model, fallback=False,
            )
        )

        # Decide whether to hedge
        hedge_eligible = len(routing_order) >= 2 and random.random() < HEDGE_RATIO
        if not hedge_eligible:
            result = await primary_task
            return result.content if result else None

        p95_ms = self.get_p95(preferred)
        hedge_delay_s = (p95_ms / 1000.0) * HEDGE_TIMEOUT_FACTOR

        try:
            result = await asyncio.wait_for(asyncio.shield(primary_task), timeout=hedge_delay_s)
            return result.content if result else None
        except asyncio.TimeoutError:
            pass  # primary is slow -- launch hedge

        second_provider = routing_order[1]
        HEDGE_FIRED_TOTAL.labels(primary_provider=preferred).inc()
        import logging as _logging
        _logging.getLogger(__name__).info(
            "HEDGE_FIRED: primary=%s slow (p95=%.0f ms), hedging to %s",
            preferred, p95_ms, second_provider,
        )

        hedge_task = asyncio.create_task(
            self.enhance_prompt_detailed(
                request_data, analysis_data, base_prompt,
                provider=second_provider, model=None, fallback=False,
            )
        )

        done, pending = await asyncio.wait(
            {primary_task, hedge_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for t in pending:
            t.cancel()

        winner_task = next(iter(done))
        try:
            result = winner_task.result()
            return result.content if result else None
        except Exception:
            return None

    def get_provider_status(self) -> dict:
        return {
            "openai_available": self.is_openai_available(),
            "groq_available": self.is_groq_available(),
            "claude_available": self.is_claude_available(),
            "gemini_available": self.is_gemini_available(),
            "ollama_available": self.is_ollama_available(),
        }

    async def _enhance_prompt_with_groq_detailed(
        self,
        request_data: dict,
        analysis_data: dict,
        base_prompt: str,
        model: Optional[str] = None,
    ) -> Optional[LLMCallResult]:
        if not self.groq_client:
            return None

        target_mode = request_data.get("target_mode", "auto")
        if target_mode == "auto":
            complexity = analysis_data.get("complexity_level", "basic")
            target_mode = {
                "basic": "smart",
                "intermediate": "pro",
                "advanced": "architect",
                "expert": "architect"
            }.get(complexity, "architect")

        try:
            instruction = self._enhance_instruction(target_mode)
            payload_text = self._build_enhancement_payload(request_data, analysis_data, base_prompt)

            model_name = model or request_data.get("model_name") or os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
            response = await self.groq_client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": instruction},
                    {"role": "user", "content": payload_text},
                ],
                max_tokens=1000,
                temperature=0.1,
            )

            usage = self._usage_from_openai_compatible(response)
            content = (response.choices[0].message.content or "").strip()
            if not content:
                return None

            if content.startswith("{"):
                try:
                    parsed = EnhancedPromptResponse.model_validate_json(content)
                    if parsed.status == "needs_clarification":
                        final_text = json.dumps(parsed.model_dump())
                    else:
                        final_text = parsed.content
                except Exception:
                    final_text = content
            else:
                final_text = content

            cost = build_cost_breakdown(
                scope="service_llm_enhancement",
                provider="groq",
                model=model_name,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
            )
            return LLMCallResult(
                provider="groq",
                model=model_name,
                content=final_text,
                usage=usage,
                latency_ms=0,
                cost=cost,
            )
        except Exception as e:
            logger.warning("Groq enhancement failed: %s", e)
            return None

    async def _enhance_prompt_with_openai_detailed(
        self,
        request_data: dict,
        analysis_data: dict,
        base_prompt: str,
        model: Optional[str] = None,
    ) -> Optional[LLMCallResult]:
        if not self.openai_client:
            return None

        target_mode = request_data.get("target_mode", "auto")
        if target_mode == "auto":
            complexity = analysis_data.get("complexity_level", "basic")
            target_mode = {
                "basic": "smart",
                "intermediate": "pro",
                "advanced": "architect",
                "expert": "architect"
            }.get(complexity, "architect")

        try:
            instruction = self._enhance_instruction(target_mode)
            payload_text = self._build_enhancement_payload(request_data, analysis_data, base_prompt)
            model_name = model or request_data.get("model_name") or os.getenv("OPENAI_MODEL", "gpt-4")

            response = await self.openai_client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": instruction},
                    {"role": "user", "content": payload_text},
                ],
                max_tokens=1000,
                temperature=0.1,
            )

            usage = self._usage_from_openai_compatible(response)
            content = (response.choices[0].message.content or "").strip()
            if not content:
                return None

            if content.startswith("{"):
                try:
                    parsed = EnhancedPromptResponse.model_validate_json(content)
                    if parsed.status == "needs_clarification":
                        final_text = json.dumps(parsed.model_dump())
                    else:
                        final_text = parsed.content
                except Exception:
                    final_text = content
            else:
                final_text = content

            cost = build_cost_breakdown(
                scope="service_llm_enhancement",
                provider="openai",
                model=model_name,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
            )
            return LLMCallResult(
                provider="openai",
                model=model_name,
                content=final_text,
                usage=usage,
                latency_ms=0,
                cost=cost,
            )
        except Exception as e:
            logger.warning("OpenAI enhancement failed: %s", e)
            return None

    async def _enhance_prompt_with_claude_detailed(
        self,
        request_data: dict,
        analysis_data: dict,
        base_prompt: str,
        model: Optional[str] = None,
    ) -> Optional[LLMCallResult]:
        if not self.is_claude_available():
            return None

        target_mode = request_data.get("target_mode", "auto")
        if target_mode == "auto":
            complexity = analysis_data.get("complexity_level", "basic")
            target_mode = {
                "basic": "smart",
                "intermediate": "pro",
                "advanced": "architect",
                "expert": "architect"
            }.get(complexity, "architect")

        try:
            instruction = self._enhance_instruction(target_mode)
            payload_text = self._build_enhancement_payload(request_data, analysis_data, base_prompt)
            api_key = os.getenv("ANTHROPIC_API_KEY")
            headers = {
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            }
            model_name = model or os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-20241022")
            body = {
                "model": model_name,
                "max_tokens": 1200,
                "messages": [{"role": "user", "content": f"{instruction}\n\n{payload_text}"}],
            }
            resp = await self.http_client.post("https://api.anthropic.com/v1/messages", headers=headers, json=body)
            if resp.status_code >= 300:
                return None
            data = resp.json()
            usage = self._usage_from_anthropic_json(data if isinstance(data, dict) else {})
            content = data.get("content", []) if isinstance(data, dict) else []
            text = None
            if content and isinstance(content, list):
                text = (content[0].get("text") or "").strip() or None
            if not text:
                return None
            cost = build_cost_breakdown(
                scope="service_llm_enhancement",
                provider="claude",
                model=model_name,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
            )
            return LLMCallResult(
                provider="claude",
                model=model_name,
                content=text,
                usage=usage,
                latency_ms=0,
                cost=cost,
            )
        except Exception:
            return None

    async def _enhance_prompt_with_gemini_detailed(
        self,
        request_data: dict,
        analysis_data: dict,
        base_prompt: str,
        model: Optional[str] = None,
    ) -> Optional[LLMCallResult]:
        if not self.is_gemini_available():
            return None

        target_mode = request_data.get("target_mode", "auto")
        if target_mode == "auto":
            complexity = analysis_data.get("complexity_level", "basic")
            target_mode = {
                "basic": "smart",
                "intermediate": "pro",
                "advanced": "architect",
                "expert": "architect"
            }.get(complexity, "architect")

        try:
            instruction = self._enhance_instruction(target_mode)
            payload_text = self._build_enhancement_payload(request_data, analysis_data, base_prompt)
            api_key = os.getenv("GEMINI_API_KEY")
            model_name = model or os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
            body = {
                "contents": [
                    {"parts": [{"text": f"{instruction}\n\n{payload_text}"}]}
                ]
            }
            resp = await self.http_client.post(url, json=body)
            if resp.status_code >= 300:
                return None
            data = resp.json()
            usage = self._usage_from_gemini_json(data if isinstance(data, dict) else {})
            candidates = data.get("candidates", []) if isinstance(data, dict) else []
            if not candidates:
                return None
            parts = candidates[0].get("content", {}).get("parts", [])
            if not parts:
                return None
            text = (parts[0].get("text") or "").strip() or None
            if not text:
                return None
            cost = build_cost_breakdown(
                scope="service_llm_enhancement",
                provider="gemini",
                model=model_name,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
            )
            return LLMCallResult(
                provider="gemini",
                model=model_name,
                content=text,
                usage=usage,
                latency_ms=0,
                cost=cost,
            )
        except Exception:
            return None

    async def _enhance_prompt_with_ollama_detailed(
        self,
        request_data: dict,
        analysis_data: dict,
        base_prompt: str,
        model: Optional[str] = None,
    ) -> Optional[LLMCallResult]:
        if not self.is_ollama_available():
            return None

        target_mode = request_data.get("target_mode", "auto")
        if target_mode == "auto":
            complexity = analysis_data.get("complexity_level", "basic")
            target_mode = {
                "basic": "smart",
                "intermediate": "pro",
                "advanced": "architect",
                "expert": "architect"
            }.get(complexity, "architect")

        try:
            instruction = self._enhance_instruction(target_mode)
            payload_text = self._build_enhancement_payload(request_data, analysis_data, base_prompt)
            base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
            model_name = model or os.getenv("OLLAMA_MODEL", "llama3.1")
            body = {"model": model_name, "prompt": f"{instruction}\n\n{payload_text}", "stream": False}
            resp = await self.http_client.post(f"{base_url}/api/generate", json=body)
            if resp.status_code >= 300:
                return None
            data = resp.json()
            text = (data.get("response") or "").strip() or None
            if not text:
                return None
            usage = self._usage_from_ollama_json(data if isinstance(data, dict) else {})
            cost = build_cost_breakdown(
                scope="service_llm_enhancement",
                provider="ollama",
                model=model_name,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
            )
            return LLMCallResult(
                provider="ollama",
                model=model_name,
                content=text,
                usage=usage,
                latency_ms=0,
                cost=cost,
            )
        except Exception:
            return None

    async def get_embeddings(self, text: str, model: str = "text-embedding-3-small") -> Optional[list[float]]:
        """
        Generate an embedding vector for the given text.

        Uses OpenAI's Embeddings API when an OpenAI client is available.
        Falls back to a deterministic mock vector (seeded hash) when running
        offline or in test environments -- this keeps the MemoryService fully
        functional without a real API key.

        Returns
        -------
        list[float] | None
            A 1536-dimensional float vector, or None on hard failure.
        """
        text = (text or "").strip()[:8000]  # guard against oversized inputs
        if not text:
            return None

        if self.openai_client:
            try:
                resp = await self.openai_client.embeddings.create(
                    input=[text],
                    model=model,
                )
                return resp.data[0].embedding
            except Exception as exc:
                logger.warning("get_embeddings: OpenAI call failed (%s) -- falling back to mock", exc)

        # ── Deterministic mock fallback (no API key required) ─────────────────
        # Produces a pseudo-random but reproducible unit vector so that
        # similarity search still works in offline / test mode.
        import hashlib, struct, math
        seed_bytes = hashlib.sha256(text.encode()).digest()
        dim = 1536
        raw: list[float] = []
        for i in range(dim):
            chunk = seed_bytes[(i * 4) % len(seed_bytes): (i * 4) % len(seed_bytes) + 4]
            if len(chunk) < 4:
                chunk = (chunk + seed_bytes)[:4]
            (val,) = struct.unpack("f", chunk)
            raw.append(float(val) if math.isfinite(val) else 0.0)
        # L2-normalise
        magnitude = math.sqrt(sum(v * v for v in raw)) or 1.0
        return [v / magnitude for v in raw]

    async def judge_prompt(self, prompt_text: str, context: Optional[dict] = None, provider: str = "openai") -> Optional[dict]:
        """LLM judge: returns score + feedback."""
        judge_instruction = (
            "You are a strict prompt quality judge.\n"
            "Evaluate using dimensions 1-10: clarity, specificity, context_completeness, constraint_quality, output_control.\n"
            "Penalize prompts that omit: (a) explicit trade-offs or priorities when goals could conflict, "
            "(b) mapping assumptions to concrete decisions, (c) measurable or checkable success criteria.\n"
            "Return only valid JSON matching the JudgeResponse schema.\n"
            "Do not include markdown or extra prose."
        )
        user_payload = {
            "prompt": prompt_text,
            "context": context or {},
        }
        provider = (provider or "openai").lower()

        try:
            if provider == "groq" and self.groq_client:
                response = await self.groq_client.chat.completions.create(
                    model="llama-3.1-8b-instant",
                    messages=[
                        {"role": "system", "content": judge_instruction},
                        {"role": "user", "content": json.dumps(user_payload)},
                    ],
                    max_tokens=300,
                    temperature=0.1,
                )
                content = response.choices[0].message.content.strip()
                try:
                    return JudgeResponse.model_validate_json(content).model_dump()
                except Exception:
                    parsed = self._extract_json_object(content)
                    return JudgeResponse.model_validate(parsed).model_dump() if parsed else None

            if self.openai_client:
                response = await self.openai_client.chat.completions.create(
                    model="gpt-4",
                    messages=[
                        {"role": "system", "content": judge_instruction},
                        {"role": "user", "content": json.dumps(user_payload)},
                    ],
                    max_tokens=350,
                    temperature=0.1,
                )
                content = response.choices[0].message.content.strip()
                try:
                    return JudgeResponse.model_validate_json(content).model_dump()
                except Exception:
                    parsed = self._extract_json_object(content)
                    return JudgeResponse.model_validate(parsed).model_dump() if parsed else None
        except Exception as e:
            logger.warning("LLM judge failed: %s", e)
            return None

        return None


_llm_service_health: Optional["LLMService"] = None
_llm_service_shared: Optional["LLMService"] = None


def get_llm_service() -> "LLMService":
    """Single shared instance for all request paths (avoids per-request client churn)."""
    global _llm_service_shared
    if _llm_service_shared is None:
        _llm_service_shared = LLMService()
    return _llm_service_shared


def get_llm_service_for_health() -> "LLMService":
    """Single shared instance for /health availability checks (avoids per-request client churn)."""
    global _llm_service_health
    if _llm_service_health is None:
        _llm_service_health = get_llm_service()
    return _llm_service_health
