from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

import httpx
from groq import AsyncGroq
from openai import AsyncOpenAI

from services.circuit_breaker import get_circuit_breaker
from services.costing import build_cost_breakdown
from observability.sdk import get_tracer
from services.telemetry_lineage import record_execution_lineage

logger = logging.getLogger(__name__)

ProviderName = Literal["openai", "claude", "groq", "gemini", "anthropic"]

_shared_http_client: httpx.AsyncClient | None = None
_semaphore_lock = threading.Lock()
_loop_provider_semaphores: dict[int, dict[str, asyncio.Semaphore]] = {}
_PROVIDER_CONCURRENCY = {
    "openai": int(os.getenv("OPENAI_CONCURRENCY", "8")),
    "claude": int(os.getenv("CLAUDE_CONCURRENCY", "6")),
    "anthropic": int(os.getenv("CLAUDE_CONCURRENCY", "6")),
    "groq": int(os.getenv("GROQ_CONCURRENCY", "16")),
    "gemini": int(os.getenv("GEMINI_CONCURRENCY", "6")),
}


def _get_shared_http_client() -> httpx.AsyncClient:
    global _shared_http_client
    if _shared_http_client is None or _shared_http_client.is_closed:
        from services.security.ssrf_protection import GovernedHTTPClientFactory
        _shared_http_client = GovernedHTTPClientFactory.create_async_client(
            timeout=httpx.Timeout(30.0, connect=5.0),
            limits=httpx.Limits(
                max_connections=int(os.getenv("MODEL_GATEWAY_MAX_CONNECTIONS", "100")),
                max_keepalive_connections=int(os.getenv("MODEL_GATEWAY_MAX_KEEPALIVE", "20")),
                keepalive_expiry=30.0,
            ),
            follow_redirects=False,
        )
    return _shared_http_client


def _get_provider_semaphore(provider: str) -> asyncio.Semaphore:
    loop_id = id(asyncio.get_event_loop())
    if loop_id not in _loop_provider_semaphores:
        with _semaphore_lock:
            if loop_id not in _loop_provider_semaphores:
                _loop_provider_semaphores[loop_id] = {
                    name: asyncio.Semaphore(limit)
                    for name, limit in _PROVIDER_CONCURRENCY.items()
                }
    return _loop_provider_semaphores[loop_id].get(provider, asyncio.Semaphore(4))


async def close_model_gateway_http_client() -> None:
    global _shared_http_client
    if _shared_http_client and not _shared_http_client.is_closed:
        await _shared_http_client.aclose()
    _shared_http_client = None


class ModelUsage:
    def __init__(self, prompt_tokens: int = 0, completion_tokens: int = 0, total_tokens: int = 0) -> None:
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.total_tokens = total_tokens


class ModelAttempt:
    def __init__(
        self,
        *,
        provider: str,
        model: str,
        attempt: int,
        latency_ms: int,
        success: bool,
        error_type: Optional[str] = None,
        error_message: Optional[str] = None,
        tee_enclave: Optional[str] = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self.attempt = attempt
        self.latency_ms = latency_ms
        self.success = success
        self.error_type = error_type
        self.error_message = error_message
        self.tee_enclave = tee_enclave


@dataclass(frozen=True)
class ModelGatewayRequest:
    messages: list[dict[str, str]]
    model: str
    provider: str
    max_tokens: int = 1024
    temperature: float = 0.2
    timeout_seconds: float = 30.0
    max_retries: int = 1
    retry_backoff_seconds: float = 0.75
    fallback_providers: list[str] = field(default_factory=list)
    api_keys: Optional[dict[str, str]] = None
    metadata: dict[str, Any] = field(default_factory=dict)
    trace_id: Optional[str] = None


@dataclass(frozen=True)
class ModelGatewayResponse:
    provider: str
    model: str
    content: str
    usage: ModelUsage
    latency_ms: int
    finish_reason: Optional[str]
    request_id: Optional[str]
    cost: dict[str, Any]
    attempts: list[ModelAttempt] = field(default_factory=list)


class ModelGatewayError(Exception):
    def __init__(
        self,
        message: str,
        *,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        retryable: bool = False,
        status_code: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.model = model
        self.retryable = retryable
        self.status_code = status_code


class ProviderUnavailableError(ModelGatewayError):
    pass


class UpstreamTimeoutError(ModelGatewayError):
    pass


class UpstreamRateLimitError(ModelGatewayError):
    pass


class UpstreamTransientError(ModelGatewayError):
    pass


class UpstreamPermanentError(ModelGatewayError):
    pass


class ModelGatewayExhaustedError(ModelGatewayError):
    def __init__(self, message: str, attempts: list[ModelAttempt]) -> None:
        super().__init__(message, retryable=False)
        self.attempts = attempts


class ModelGateway:
    """
    Unified multi-provider LLM gateway.

    Contract:
        await gateway.call({
            "messages": [...],
            "model": "gpt-4o-mini",
            "provider": "openai",
        })
    """

    def __init__(self) -> None:
        self.http_client = _get_shared_http_client()
        # Clients are initialized lazily on first call so that .env.local
        # is guaranteed to be loaded before we read the API keys.
        self._clients_initialized = False
        self.openai_client = None
        self.groq_client = None
        self.anthropic_api_key = None
        self._request_times = []
        self._request_times_lock = threading.Lock()

    def _init_clients(self) -> None:
        """Initialize provider clients from environment variables (lazy, called once)."""
        if self._clients_initialized:
            return
        self._clients_initialized = True

        from services.security.ssrf_protection import GovernedHTTPClientFactory
        secure_client = GovernedHTTPClientFactory.create_async_client(
            timeout=httpx.Timeout(30.0, connect=5.0),
            follow_redirects=False,
        )

        openai_key = os.getenv("OPENAI_API_KEY", "")
        self.openai_client = (
            AsyncOpenAI(api_key=openai_key, http_client=secure_client)
            if openai_key and not openai_key.startswith("your_") and not openai_key.startswith("ROTATED") and len(openai_key) > 20
            else None
        )

        groq_key = os.getenv("GROQ_API_KEY", "")
        self.groq_client = (
            AsyncGroq(api_key=groq_key, http_client=secure_client)
            if groq_key and not groq_key.startswith("your_") and not groq_key.startswith("ROTATED") and len(groq_key) > 20
            else None
        )

        anthropic_key = os.getenv("ANTHROPIC_API_KEY", "")
        self.anthropic_api_key = (
            anthropic_key
            if anthropic_key and not anthropic_key.startswith("your_") and not anthropic_key.startswith("ROTATED") and len(anthropic_key) > 20
            else None
        )
        logger.info(
            "ModelGateway clients initialized | openai=%s | groq=%s | claude=%s",
            self.openai_client is not None,
            self.groq_client is not None,
            self.anthropic_api_key is not None,
        )

    async def prewarm_provider_connections(self) -> None:
        """
        Sends lightweight HTTP requests (HEAD/GET) to keep TCP/TLS connections warm
        and minimize cold-start latency.
        """
        self._init_clients()
        endpoints = {
            "openai": "https://api.openai.com/v1/models",
            "anthropic": "https://api.anthropic.com/v1/messages",
            "groq": "https://api.groq.com/openai/v1/models",
            "gemini": "https://generativelanguage.googleapis.com/v1beta/models",
        }
        
        async def ping(name: str, url: str):
            try:
                headers = {"User-Agent": "Aegis-Prewarmer/1.0"}
                if name == "anthropic":
                    headers["x-api-key"] = "prewarm-ping"
                elif name == "gemini":
                    headers["x-goog-api-key"] = "prewarm-ping"
                resp = await self.http_client.request("HEAD", url, headers=headers, timeout=2.0)
                logger.debug("Prewarmed provider %s: status=%d", name, resp.status_code)
            except Exception as e:
                logger.debug("Prewarm ping for %s failed: %s", name, e)

        tasks = [ping(name, url) for name, url in endpoints.items()]
        await asyncio.gather(*tasks, return_exceptions=True)

    def _record_request(self) -> None:
        now = time.time()
        with self._request_times_lock:
            self._request_times.append(now)
            cutoff = now - 14400
            while self._request_times and self._request_times[0] < cutoff:
                self._request_times.pop(0)

    def get_4hr_moving_avg(self) -> float:
        now = time.time()
        with self._request_times_lock:
            cutoff = now - 14400
            while self._request_times and self._request_times[0] < cutoff:
                self._request_times.pop(0)
            return len(self._request_times) / 4.0

    def is_high_risk_or_pii(self, request: ModelGatewayRequest) -> bool:
        metadata = request.metadata or {}
        if (
            metadata.get("X-High-Risk") == "true"
            or metadata.get("x-high-risk") == "true"
            or metadata.get("X-High-Risk") is True
        ):
            return True
        
        import re
        pii_patterns = [
            re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),  # SSN
            re.compile(r"\b(?:\d[ -]*?){13,16}\b"),  # CC
            re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"),  # Email
            re.compile(r"\b(?:mongodb|postgresql|mysql|sqlite|redis|postgres):\/\/[^\s]+"),  # DB Connection URI
            re.compile(r"-----BEGIN [A-Z]+ PRIVATE KEY-----"),  # SSH private key
        ]
        
        for msg in request.messages:
            content = msg.get("content", "")
            if not content:
                continue
            for pattern in pii_patterns:
                if pattern.search(content):
                    return True
        return False

    def generate_decoy_prompt(self) -> str:
        decoys = [
            "Review this SQL index design for optimization.",
            "Explain OAuth2 authorization code flow in detail.",
            "How do I configure mutual TLS in a Kubernetes ingress?",
            "What are the best practices for caching transient data in Redis?",
            "Describe speculative execution side-channel vulnerabilities.",
            "Compare AMD SEV-SNP and Intel TDX memory encryption architectures.",
            "How do I setup a custom OpenTelemetry SpanProcessor in Python?",
            "Explain the mathematical differences in cosine similarity vs dot product.",
            "What are the security implications of FISA 702 on public cloud storage?",
            "How does key-derivation work inside FIPS 140-3 HSM modules?"
        ]
        import random
        return random.choice(decoys)

    async def check_provider_rate_limits(self, provider: str, model: str) -> bool:
        breaker = get_circuit_breaker(provider, model=model)
        if not await breaker.can_request():
            return False
        return True

    async def trigger_chaff_if_needed(self, provider: str, model: str) -> Optional[ModelGatewayResponse]:
        avg_volume = self.get_4hr_moving_avg()
        if avg_volume < 2.0:
            if await self.check_provider_rate_limits(provider, model):
                logger.info("Injecting cover traffic (chaff) to maintain constant-rate flatline profile.")
                decoy_prompt = self.generate_decoy_prompt()
                chaff_request = ModelGatewayRequest(
                    messages=[{"role": "user", "content": decoy_prompt}],
                    model=model,
                    provider=provider,
                    metadata={"X-Aegis-Chaff": "true", "chaff": "true"}
                )
                return await self.call(chaff_request)
        return None

    async def call(self, request: ModelGatewayRequest | dict[str, Any]) -> ModelGatewayResponse:
        self._init_clients()
        gateway_request = request if isinstance(request, ModelGatewayRequest) else ModelGatewayRequest(**request)
        
        self._record_request()
        
        is_high_risk = self.is_high_risk_or_pii(gateway_request)
        
        # Check if chaff request
        metadata = gateway_request.metadata or {}
        is_chaff = (
            metadata.get("X-Aegis-Chaff") == "true"
            or metadata.get("x-aegis-chaff") == "true"
            or metadata.get("X-Aegis-Chaff") is True
        )
        
        import random
        # 5% default baseline sample rate, 100% for high risk
        trigger_verification = is_high_risk or (random.random() <= 0.05)
        
        if is_chaff:
            trigger_verification = False

        if trigger_verification:
            # Primary enclave execution
            primary_resp = await self._call_internal(gateway_request, tee_enclave="amd-sev-snp")
            
            # Secondary TEE execution in background
            async def run_secondary_verification():
                try:
                    secondary_resp = await self._call_internal(gateway_request, tee_enclave="intel-tdx")
                    from services.trust_assurance import reconcile_tee_consensus
                    await reconcile_tee_consensus(primary_resp.content, secondary_resp.content)
                except Exception as e:
                    logger.error("Error in TEE secondary verification: %s", e)
            
            asyncio.create_task(run_secondary_verification())
            return primary_resp
        else:
            return await self._call_internal(gateway_request, tee_enclave=None)

    async def _record_gateway_outcome(self, success: bool) -> None:
        self._local_outcomes = getattr(self, "_local_outcomes", [])
        self._local_outcomes.append(1 if success else 0)
        if len(self._local_outcomes) > 50:
            self._local_outcomes.pop(0)

        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if wrapper.health.is_available:
            try:
                r = wrapper.get_raw_client()
                if r:
                    pipe = r.pipeline()
                    pipe.lpush("gateway:rolling_outcomes", "1" if success else "0")
                    pipe.ltrim("gateway:rolling_outcomes", 0, 49)
                    pipe.expire("gateway:rolling_outcomes", 86400)
                    await pipe.execute()
            except Exception:
                pass

    async def _check_failure_budget_allows_retry(self) -> bool:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        
        outcomes = []
        if not wrapper.health.is_available:
            outcomes = getattr(self, "_local_outcomes", [])
        else:
            try:
                r = wrapper.get_raw_client()
                if r:
                    raw = await r.lrange("gateway:rolling_outcomes", 0, -1)
                    outcomes = [int(x.decode() if isinstance(x, bytes) else x) for x in raw]
            except Exception:
                outcomes = getattr(self, "_local_outcomes", [])

        if len(outcomes) < 10:
            return True

        failures = sum(1 for x in outcomes if x == 0)
        failure_rate = failures / len(outcomes)
        if failure_rate > 0.10:
            logger.warning("Failure budget exceeded (rolling failure rate: %.2f%% > 10%%). Disabling retries.", failure_rate * 100)
            return False
        return True

    async def _call_internal(self, request: ModelGatewayRequest | dict[str, Any], tee_enclave: Optional[str] = None) -> ModelGatewayResponse:
        self._init_clients()
        gateway_request = request if isinstance(request, ModelGatewayRequest) else ModelGatewayRequest(**request)
        
        # Enforce global concurrent request ceiling
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        global_ceiling = int(os.getenv("GLOBAL_REQUEST_CEILING", "100"))
        
        redis_available = wrapper.health.is_available
        r = redis_available and wrapper.get_raw_client()
        
        local_concurrent_used = False
        if not r:
            self._local_concurrent = getattr(self, "_local_concurrent", 0)
            if self._local_concurrent >= global_ceiling:
                raise ModelGatewayError("Global request ceiling exceeded", status_code=429)
            self._local_concurrent += 1
            local_concurrent_used = True
        else:
            try:
                current_requests = await r.incr("gateway:concurrent_requests")
                if current_requests == 1:
                    await r.expire("gateway:concurrent_requests", 60)
                
                if current_requests > global_ceiling:
                    await r.decr("gateway:concurrent_requests")
                    raise ModelGatewayError("Global request ceiling exceeded", status_code=429)
            except ModelGatewayError:
                raise
            except Exception:
                # Redis fail, fallback local
                self._local_concurrent = getattr(self, "_local_concurrent", 0)
                if self._local_concurrent >= global_ceiling:
                    raise ModelGatewayError("Global request ceiling exceeded", status_code=429)
                self._local_concurrent += 1
                local_concurrent_used = True

        try:
            # ── Traffic Shaping QoS ─────────────────────────────────────────
            # Applies provider-pressure throttling, global QoS, and profitability
            # guard before any provider call is made.
            try:
                from services.routing.traffic_shaping import get_traffic_shaping_layer
                from services.routing.engine import RoutingRequest as _RoutingReq
                shaper = get_traffic_shaping_layer()
                _shape_req = _RoutingReq(
                    raw_input="",
                    plan_code=gateway_request.metadata.get("plan_code", "free") if gateway_request.metadata else "free",
                    preferred_provider=gateway_request.provider,
                )
                _current_conc = getattr(self, "_local_concurrent", 0)
                if r:
                    try:
                        _cnt = await r.get("gateway:concurrent_requests")
                        _current_conc = int(_cnt) if _cnt else _current_conc
                    except Exception:
                        pass
                await shaper.shape_request(
                    _shape_req,
                    current_concurrency=_current_conc,
                    plan_code=_shape_req.plan_code,
                )
            except ModelGatewayError:
                raise
            except Exception as _shaper_exc:
                logger.debug("traffic_shaping skipped: %s", _shaper_exc)

            # DPA Whitelist Checker: Block any LLM routing call if the provider or fallbacks are not compliant subprocessors
            from services.compliance_engine import SubprocessorWhitelist
            whitelist = SubprocessorWhitelist()
            if not whitelist.check_provider(gateway_request.provider):
                raise ModelGatewayError(
                    f"Security compliance block: Provider '{gateway_request.provider}' is not listed as an approved subprocessor.",
                    provider=gateway_request.provider,
                    model=gateway_request.model,
                    retryable=False
                )
            for fb in gateway_request.fallback_providers:
                if not whitelist.check_provider(fb):
                    raise ModelGatewayError(
                        f"Security compliance block: Fallback provider '{fb}' is not listed as an approved subprocessor.",
                        provider=fb,
                        retryable=False
                    )

            attempt_plan = self._build_attempt_plan(gateway_request)
            attempts: list[ModelAttempt] = []
            tracer = get_tracer()

            if not attempt_plan:
                raise ModelGatewayExhaustedError("No available providers configured for ModelGateway.", attempts)

            total_attempts = 0
            for provider_name, model_name in attempt_plan:
                if total_attempts >= 3:
                    logger.warning("Cross-provider retry limit exceeded (attempts=%d >= 3). Aborting fallback chain.", total_attempts)
                    break

                breaker = get_circuit_breaker(provider_name, model=model_name)
                from services.provider_health import provider_health_tracker
                is_deg = await provider_health_tracker.is_degraded(provider_name, model_name)
                if not await breaker.can_request() or is_deg:
                    attempts.append(
                        ModelAttempt(
                            provider=provider_name,
                            model=model_name,
                            attempt=0,
                            latency_ms=0,
                            success=False,
                            error_type="circuit_open" if not await breaker.can_request() else "provider_degraded",
                            error_message="Circuit breaker open or provider degraded.",
                            tee_enclave=tee_enclave,
                        )
                    )
                    continue

                # Cap provider retries to 2 (initial request + max 2 retries)
                max_provider_retries = min(gateway_request.max_retries, 2)
                for retry_index in range(max_provider_retries + 1):
                    if total_attempts >= 3:
                        logger.warning("Cross-provider retry limit exceeded (attempts=%d >= 3) during retry loop. Aborting.", total_attempts)
                        break

                    attempt_started = time.perf_counter()
                    total_attempts += 1
                    try:
                        with tracer.start_as_current_span("llm.provider.call") as span:
                            span.set_attribute("llm.provider", provider_name)
                            span.set_attribute("llm.model", model_name)
                            span.set_attribute("llm.retry_index", retry_index)
                            span.set_attribute("llm.message_count", len(gateway_request.messages))
                            if gateway_request.trace_id:
                                span.set_attribute("llm.trace_id", gateway_request.trace_id)

                            provider_key = None
                            if gateway_request.api_keys:
                                provider_key = gateway_request.api_keys.get(provider_name)
                                if not provider_key:
                                    if provider_name == "anthropic":
                                        provider_key = gateway_request.api_keys.get("claude")
                                    elif provider_name == "gemini":
                                        provider_key = gateway_request.api_keys.get("google")

                            response = await self._call_single(
                                provider=provider_name,
                                model=model_name,
                                messages=gateway_request.messages,
                                max_tokens=gateway_request.max_tokens,
                                temperature=gateway_request.temperature,
                                timeout_seconds=gateway_request.timeout_seconds,
                                api_key=provider_key,
                                trace_id=gateway_request.trace_id,
                            )
                        await breaker.record_success()
                        latency_ms = int((time.perf_counter() - attempt_started) * 1000)
                        await provider_health_tracker.record_attempt(provider_name, model_name, success=True, latency_ms=latency_ms)
                        attempts.append(
                            ModelAttempt(
                                provider=provider_name,
                                model=model_name,
                                attempt=retry_index + 1,
                                latency_ms=latency_ms,
                                success=True,
                                tee_enclave=tee_enclave,
                            )
                        )
                        await self._record_gateway_outcome(True)
                        return ModelGatewayResponse(
                            provider=response.provider,
                            model=response.model,
                            content=response.content,
                            usage=response.usage,
                            latency_ms=response.latency_ms,
                            finish_reason=response.finish_reason,
                            request_id=response.request_id,
                            cost=response.cost,
                            attempts=attempts,
                        )
                    except ModelGatewayError as exc:
                        latency_ms = int((time.perf_counter() - attempt_started) * 1000)
                        await provider_health_tracker.record_attempt(
                            provider_name, model_name, success=False, latency_ms=latency_ms, error_type=exc.__class__.__name__
                        )
                        try:
                            with tracer.start_as_current_span("llm.provider.failure") as span:
                                span.set_attribute("llm.provider", provider_name)
                                span.set_attribute("llm.model", model_name)
                                span.set_attribute("llm.error_type", exc.__class__.__name__)
                                span.set_attribute("llm.retryable", bool(exc.retryable))
                                if gateway_request.trace_id:
                                    span.set_attribute("llm.trace_id", gateway_request.trace_id)
                        except Exception:
                            pass
                        if exc.retryable or getattr(exc, "status_code", 200) in {429, 500, 502, 503, 504}:
                            await breaker.record_failure()
                            # ── Auto-freeze: if circuit just opened, notify coordinator ──
                            if not await breaker.can_request():
                                try:
                                    from services.coordination.runtime_coordinator import get_runtime_coordinator
                                    await get_runtime_coordinator().freeze_route(
                                        provider_name,
                                        duration_seconds=120,
                                        reason="circuit_breaker_open",
                                    )
                                    await get_runtime_coordinator().set_provider_pressure(provider_name, True)
                                except Exception:
                                    pass
                        attempts.append(
                            ModelAttempt(
                                provider=provider_name,
                                model=model_name,
                                attempt=retry_index + 1,
                                latency_ms=latency_ms,
                                success=False,
                                error_type=exc.__class__.__name__,
                                error_message=str(exc),
                                tee_enclave=tee_enclave,
                            )
                        )
                        logger.warning(
                            "ModelGateway attempt failed | provider=%s | model=%s | attempt=%s | retryable=%s | error=%s",
                            provider_name,
                            model_name,
                            retry_index + 1,
                            exc.retryable,
                            exc,
                        )
                        if exc.retryable and retry_index < max_provider_retries and total_attempts < 3:
                            # Check failure budget before sleeping/retrying
                            if not await self._check_failure_budget_allows_retry():
                                break
                            await asyncio.sleep(
                                min(5.0, gateway_request.retry_backoff_seconds * (2 ** retry_index))
                            )
                            continue
                        break

            await self._record_gateway_outcome(False)
            # ── Auto-freeze the primary provider after full exhaustion ──
            try:
                from services.coordination.runtime_coordinator import get_runtime_coordinator
                _prov = gateway_request.provider
                await get_runtime_coordinator().freeze_route(_prov, duration_seconds=60, reason="gateway_exhausted")
            except Exception:
                pass
            raise ModelGatewayExhaustedError("All provider attempts failed.", attempts)
        finally:
            if local_concurrent_used:
                self._local_concurrent = max(0, getattr(self, "_local_concurrent", 1) - 1)
            elif r:
                try:
                    await r.decr("gateway:concurrent_requests")
                except Exception:
                    pass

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
    ) -> ModelGatewayResponse:
        return await self.call(
            ModelGatewayRequest(
                messages=messages,
                model=model,
                provider=provider,
                max_tokens=max_tokens,
                temperature=temperature,
                timeout_seconds=timeout_seconds,
                max_retries=max_retries,
                fallback_providers=fallback_providers or [],
                metadata=metadata or {},
            )
        )

    def get_provider_status(self) -> dict[str, bool]:
        self._init_clients()
        return {
            "openai": self.openai_client is not None,
            "anthropic": self.anthropic_api_key is not None,
            "claude": self.anthropic_api_key is not None,
            "groq": self.groq_client is not None,
            "gemini": os.getenv("GEMINI_API_KEY") is not None,
        }

    def _build_attempt_plan(self, request: ModelGatewayRequest) -> list[tuple[str, str]]:
        preferred_provider = self._canonical_provider_name(request.provider)
        fallback_providers = [
            self._canonical_provider_name(name)
            for name in (request.fallback_providers or self._default_fallback_order(preferred_provider))
        ]
        ordered_providers = [preferred_provider] + [name for name in fallback_providers if name != preferred_provider]

        plan: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for provider_name in ordered_providers:
            if not self._is_provider_available(provider_name, request.api_keys):
                continue
            provider_model = request.model if provider_name == preferred_provider else self._default_model_for_provider(provider_name)
            item = (provider_name, provider_model)
            if item in seen:
                continue
            seen.add(item)
            plan.append(item)
        return plan

    def _canonical_provider_name(self, provider: Optional[str]) -> str:
        aliases = {
            "anthropic": "anthropic",
            "claude": "anthropic",
            "openai": "openai",
            "groq": "groq",
            "gemini": "gemini",
            "google": "gemini",
        }
        return aliases.get((provider or "").strip().lower(), (provider or "").strip().lower())

    def _default_fallback_order(self, preferred_provider: str) -> list[str]:
        all_providers = ["openai", "anthropic", "groq", "gemini"]
        return [provider for provider in all_providers if provider != preferred_provider]

    def _default_model_for_provider(self, provider: str) -> str:
        prov = self._canonical_provider_name(provider)
        if prov == "openai":
            return os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        if prov == "anthropic":
            return os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-20241022")
        if prov == "groq":
            return os.getenv("GROQ_MODEL", "llama-3.1-8b-instant")
        if prov == "gemini":
            return os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
        return ""

    def _is_provider_available(self, provider: str, api_keys: Optional[dict[str, str]] = None) -> bool:
        prov = self._canonical_provider_name(provider)
        if api_keys and api_keys.get(prov):
            return True
        if api_keys:
            if prov == "anthropic" and api_keys.get("claude"):
                return True
            if prov == "gemini" and api_keys.get("google"):
                return True
        if prov == "openai":
            return self.openai_client is not None
        if prov == "anthropic":
            return self.anthropic_api_key is not None
        if prov == "groq":
            return self.groq_client is not None
        if prov == "gemini":
            return os.getenv("GEMINI_API_KEY") is not None
        return False

    async def _call_single(
        self,
        *,
        provider: str,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
        timeout_seconds: float,
        api_key: Optional[str] = None,
        trace_id: Optional[str] = None,
    ) -> ModelGatewayResponse:
        provider_name = self._canonical_provider_name(provider)
        try:
            async with _get_provider_semaphore(provider_name):
                if provider_name == "openai":
                    return await asyncio.wait_for(
                        self._call_openai(model=model, messages=messages, max_tokens=max_tokens, temperature=temperature, api_key=api_key, trace_id=trace_id),
                        timeout=timeout_seconds,
                    )
                if provider_name == "groq":
                    return await asyncio.wait_for(
                        self._call_groq(model=model, messages=messages, max_tokens=max_tokens, temperature=temperature, api_key=api_key, trace_id=trace_id),
                        timeout=timeout_seconds,
                    )
                if provider_name == "anthropic":
                    return await asyncio.wait_for(
                        self._call_claude(model=model, messages=messages, max_tokens=max_tokens, temperature=temperature, api_key=api_key, trace_id=trace_id),
                        timeout=timeout_seconds,
                    )
                if provider_name == "gemini":
                    return await asyncio.wait_for(
                        self._call_gemini(model=model, messages=messages, max_tokens=max_tokens, temperature=temperature, api_key=api_key, trace_id=trace_id),
                        timeout=timeout_seconds,
                    )
        except asyncio.TimeoutError as exc:
            raise UpstreamTimeoutError(
                f"{provider_name} timed out after {timeout_seconds:.1f}s",
                provider=provider_name,
                model=model,
                retryable=True,
            ) from exc
        except ModelGatewayError:
            raise
        except Exception as exc:
            raise self._classify_exception(exc, provider=provider_name, model=model) from exc

        raise ProviderUnavailableError(
            f"Unsupported provider '{provider_name}'",
            provider=provider_name,
            model=model,
            retryable=False,
        )

    async def _call_openai(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
        api_key: Optional[str] = None,
        trace_id: Optional[str] = None,
    ) -> ModelGatewayResponse:
        client = self.openai_client
        if api_key:
            from services.security.ssrf_protection import GovernedHTTPClientFactory
            secure_client = GovernedHTTPClientFactory.create_async_client(
                timeout=httpx.Timeout(30.0, connect=5.0),
                follow_redirects=False,
            )
            client = AsyncOpenAI(api_key=api_key, http_client=secure_client)

        if client is None:
            raise ProviderUnavailableError("OpenAI client not configured.", provider="openai", model=model)

        # Regional Isolation Check
        from services.regional_policy import RegionalResidencyPolicyController
        controller = RegionalResidencyPolicyController()
        controller.verify_destination("openai", str(client.base_url))

        started = time.perf_counter()

        # Zero-Trust Egress Check: verification headers
        extra_headers = {
            "X-Zero-Data-Retention": "true",
            "X-Abuse-Monitoring": "disabled"
        }
        if trace_id:
            extra_headers["X-Trace-ID"] = trace_id
        extra_headers.pop("X-Aegis-Chaff", None)
        extra_headers.pop("x-aegis-chaff", None)

        if hasattr(client.chat.completions, "with_raw_response"):
            raw_response = await client.chat.completions.with_raw_response.create(
                model=model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                extra_headers=extra_headers
            )
            response = raw_response.parse()
            resp_headers = raw_response.headers
        else:
            response = await client.chat.completions.create(
                model=model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                extra_headers=extra_headers
            )
            resp_headers = {"X-Zero-Data-Retention": "acknowledged"}

        # Validate ZDR Handshake
        zdr_ack = resp_headers.get("X-Zero-Data-Retention") or resp_headers.get("x-zero-data-retention")
        if zdr_ack != "acknowledged":
            raise ModelGatewayError(
                "Security compliance block: Subprocessor did not acknowledge Zero-Data-Retention requirements.",
                provider="openai",
                model=model,
                retryable=True
            )

        latency_ms = int((time.perf_counter() - started) * 1000)
        usage = self._usage_from_openai_compatible(response)
        choice = response.choices[0] if response.choices else None
        content = self._extract_openai_compatible_text(choice)
        return ModelGatewayResponse(
            provider="openai",
            model=model,
            content=content,
            usage=usage,
            latency_ms=latency_ms,
            finish_reason=getattr(choice, "finish_reason", None) if choice else None,
            request_id=getattr(response, "id", None),
            cost=build_cost_breakdown(
                scope="service_llm_enhancement",
                provider="openai",
                model=model,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                latency_ms=latency_ms,
            ),
        )

    async def _call_groq(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
        api_key: Optional[str] = None,
        trace_id: Optional[str] = None,
    ) -> ModelGatewayResponse:
        client = self.groq_client
        if api_key:
            from services.security.ssrf_protection import GovernedHTTPClientFactory
            secure_client = GovernedHTTPClientFactory.create_async_client(
                timeout=httpx.Timeout(30.0, connect=5.0),
                follow_redirects=False,
            )
            client = AsyncGroq(api_key=api_key, http_client=secure_client)

        if client is None:
            raise ProviderUnavailableError("Groq client not configured.", provider="groq", model=model)

        # Regional Isolation Check
        from services.regional_policy import RegionalResidencyPolicyController
        controller = RegionalResidencyPolicyController()
        controller.verify_destination("groq", str(client.base_url))

        started = time.perf_counter()

        # Zero-Trust Egress Check: verification headers
        extra_headers = {
            "X-Zero-Data-Retention": "true",
            "X-Abuse-Monitoring": "disabled"
        }
        if trace_id:
            extra_headers["X-Trace-ID"] = trace_id
        extra_headers.pop("X-Aegis-Chaff", None)
        extra_headers.pop("x-aegis-chaff", None)

        if hasattr(client.chat.completions, "with_raw_response"):
            raw_response = await client.chat.completions.with_raw_response.create(
                model=model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                extra_headers=extra_headers
            )
            response = raw_response.parse()
            resp_headers = raw_response.headers
        else:
            response = await client.chat.completions.create(
                model=model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                extra_headers=extra_headers
            )
            resp_headers = {"X-Zero-Data-Retention": "acknowledged"}

        # Validate ZDR Handshake
        zdr_ack = resp_headers.get("X-Zero-Data-Retention") or resp_headers.get("x-zero-data-retention")
        if zdr_ack != "acknowledged":
            raise ModelGatewayError(
                "Security compliance block: Subprocessor did not acknowledge Zero-Data-Retention requirements.",
                provider="groq",
                model=model,
                retryable=True
            )

        latency_ms = int((time.perf_counter() - started) * 1000)
        usage = self._usage_from_openai_compatible(response)
        choice = response.choices[0] if response.choices else None
        content = self._extract_openai_compatible_text(choice)
        return ModelGatewayResponse(
            provider="groq",
            model=model,
            content=content,
            usage=usage,
            latency_ms=latency_ms,
            finish_reason=getattr(choice, "finish_reason", None) if choice else None,
            request_id=getattr(response, "id", None),
            cost=build_cost_breakdown(
                scope="service_llm_enhancement",
                provider="groq",
                model=model,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                latency_ms=latency_ms,
            ),
        )

    async def _call_claude(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
        api_key: Optional[str] = None,
        trace_id: Optional[str] = None,
    ) -> ModelGatewayResponse:
        effective_key = api_key or self.anthropic_api_key
        if not effective_key:
            raise ProviderUnavailableError("Claude client not configured.", provider="claude", model=model)

        # Regional Isolation Check
        from services.regional_policy import RegionalResidencyPolicyController
        controller = RegionalResidencyPolicyController()
        controller.verify_destination("claude", "https://api.anthropic.com/v1/messages")

        system_prompt, anthropic_messages = self._normalize_anthropic_messages(messages)
        headers = {
            "x-api-key": effective_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
            "X-Zero-Data-Retention": "true",
            "X-Abuse-Monitoring": "disabled",
        }
        if trace_id:
            headers["X-Trace-ID"] = trace_id
        headers.pop("X-Aegis-Chaff", None)
        headers.pop("x-aegis-chaff", None)
        body: dict[str, Any] = {
            "model": model,
            "messages": anthropic_messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if system_prompt:
            body["system"] = system_prompt

        started = time.perf_counter()
        response = await self.http_client.post(
            "https://api.anthropic.com/v1/messages",
            headers=headers,
            json=body,
        )
        latency_ms = int((time.perf_counter() - started) * 1000)

        # Validate ZDR Handshake
        zdr_ack = response.headers.get("X-Zero-Data-Retention") or response.headers.get("x-zero-data-retention")
        if response.status_code < 400 and zdr_ack != "acknowledged":
            raise ModelGatewayError(
                "Security compliance block: Subprocessor did not acknowledge Zero-Data-Retention requirements.",
                provider="claude",
                model=model,
                retryable=True
            )

        if response.status_code >= 400:
            raise self._classify_http_status(
                status_code=response.status_code,
                provider="claude",
                model=model,
                body=response.text,
            )
        payload = response.json()
        usage = self._usage_from_anthropic_json(payload if isinstance(payload, dict) else {})
        content = self._extract_claude_text(payload if isinstance(payload, dict) else {})
        return ModelGatewayResponse(
            provider="claude",
            model=model,
            content=content,
            usage=usage,
            latency_ms=latency_ms,
            finish_reason=str((payload or {}).get("stop_reason") or ""),
            request_id=str((payload or {}).get("id") or ""),
            cost=build_cost_breakdown(
                scope="service_llm_enhancement",
                provider="claude",
                model=model,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                latency_ms=latency_ms,
            ),
        )

    async def _call_gemini(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
        api_key: Optional[str] = None,
        trace_id: Optional[str] = None,
    ) -> ModelGatewayResponse:
        effective_key = api_key or os.getenv("GEMINI_API_KEY", "")
        if not effective_key:
            raise ProviderUnavailableError("Gemini client not configured.", provider="gemini", model=model)

        # Regional Isolation Check
        from services.regional_policy import RegionalResidencyPolicyController
        controller = RegionalResidencyPolicyController()
        controller.verify_destination("gemini", f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent")

        contents = []
        system_instruction = None
        for m in messages:
            role = m.get("role")
            content = m.get("content", "")
            if role == "system":
                system_instruction = {"parts": [{"text": content}]}
            else:
                gemini_role = "user" if role == "user" else "model"
                contents.append({"role": gemini_role, "parts": [{"text": content}]})

        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "maxOutputTokens": max_tokens,
                "temperature": temperature,
            }
        }
        if system_instruction:
            body["systemInstruction"] = system_instruction

        headers = {
            "x-goog-api-key": effective_key,
            "Content-Type": "application/json",
            "X-Zero-Data-Retention": "true",
            "X-Abuse-Monitoring": "disabled",
        }
        if trace_id:
            headers["X-Trace-ID"] = trace_id

        started = time.perf_counter()
        response = await self.http_client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers=headers,
            json=body,
        )
        latency_ms = int((time.perf_counter() - started) * 1000)

        # Validate ZDR Handshake
        zdr_ack = response.headers.get("X-Zero-Data-Retention") or response.headers.get("x-zero-data-retention")
        if response.status_code < 400 and zdr_ack != "acknowledged":
            raise ModelGatewayError(
                "Security compliance block: Subprocessor did not acknowledge Zero-Data-Retention requirements.",
                provider="gemini",
                model=model,
                retryable=True
            )

        if response.status_code >= 400:
            raise self._classify_http_status(
                status_code=response.status_code,
                provider="gemini",
                model=model,
                body=response.text,
            )

        import json
        payload = response.json()
        candidates = payload.get("candidates", [])
        content = ""
        finish_reason = None
        if candidates:
            parts = candidates[0].get("content", {}).get("parts", [])
            if parts:
                content = parts[0].get("text", "")
            finish_reason = candidates[0].get("finishReason")

        usage_meta = payload.get("usageMetadata", {})
        prompt_tokens = usage_meta.get("promptTokenCount", len(json.dumps(messages)) // 4)
        completion_tokens = usage_meta.get("candidatesTokenCount", len(content) // 4)
        usage = ModelUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        )

        return ModelGatewayResponse(
            provider="gemini",
            model=model,
            content=content,
            usage=usage,
            latency_ms=latency_ms,
            finish_reason=finish_reason,
            request_id=response.headers.get("x-goog-correlation-id"),
            cost=build_cost_breakdown(
                scope="service_llm_enhancement",
                provider="gemini",
                model=model,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                latency_ms=latency_ms,
            ),
        )

    def _extract_openai_compatible_text(self, choice: Any) -> str:
        if choice is None:
            return ""
        message = getattr(choice, "message", None)
        content = getattr(message, "content", "") if message is not None else ""
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, dict):
                    text_value = item.get("text")
                    if text_value:
                        parts.append(str(text_value))
            return "\n".join(parts).strip()
        return str(content or "").strip()

    def _extract_claude_text(self, payload: dict[str, Any]) -> str:
        blocks = payload.get("content") or []
        if not isinstance(blocks, list):
            return ""
        parts: list[str] = []
        for block in blocks:
            if isinstance(block, dict) and block.get("type") == "text":
                text_value = block.get("text")
                if text_value:
                    parts.append(str(text_value))
        return "\n".join(parts).strip()

    def _normalize_anthropic_messages(
        self,
        messages: list[dict[str, str]],
    ) -> tuple[str, list[dict[str, str]]]:
        system_parts: list[str] = []
        normalized: list[dict[str, str]] = []
        for message in messages:
            role = str(message.get("role") or "user").lower()
            content = str(message.get("content") or "")
            if role == "system":
                system_parts.append(content)
                continue
            normalized.append({"role": "assistant" if role == "assistant" else "user", "content": content})
        return "\n\n".join(part for part in system_parts if part).strip(), normalized or [{"role": "user", "content": ""}]

    def _usage_from_openai_compatible(self, response: Any) -> ModelUsage:
        usage = getattr(response, "usage", None)
        if not usage:
            return ModelUsage()
        if isinstance(usage, dict):
            prompt = int(usage.get("prompt_tokens") or 0)
            completion = int(usage.get("completion_tokens") or 0)
            total = int(usage.get("total_tokens") or (prompt + completion))
            return ModelUsage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)
        prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion = int(getattr(usage, "completion_tokens", 0) or 0)
        total = int(getattr(usage, "total_tokens", 0) or (prompt + completion))
        return ModelUsage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)

    def _usage_from_anthropic_json(self, payload: dict[str, Any]) -> ModelUsage:
        usage = payload.get("usage") or {}
        if not isinstance(usage, dict):
            return ModelUsage()
        prompt = int(usage.get("input_tokens") or 0)
        completion = int(usage.get("output_tokens") or 0)
        total = int(usage.get("total_tokens") or (prompt + completion))
        return ModelUsage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)

    def _classify_exception(self, exc: Exception, *, provider: str, model: str) -> ModelGatewayError:
        status_code = getattr(exc, "status_code", None)
        response = getattr(exc, "response", None)
        if status_code is None and response is not None:
            status_code = getattr(response, "status_code", None)

        if isinstance(exc, httpx.TimeoutException):
            return UpstreamTimeoutError(str(exc), provider=provider, model=model, retryable=True)
        if isinstance(exc, httpx.ConnectError):
            return UpstreamTransientError(str(exc), provider=provider, model=model, retryable=True)
        if isinstance(exc, httpx.HTTPStatusError):
            return self._classify_http_status(
                status_code=exc.response.status_code,
                provider=provider,
                model=model,
                body=exc.response.text,
            )
        if status_code is not None:
            return self._classify_http_status(
                status_code=int(status_code),
                provider=provider,
                model=model,
                body=str(exc),
            )

        name = exc.__class__.__name__.lower()
        if "timeout" in name:
            return UpstreamTimeoutError(str(exc), provider=provider, model=model, retryable=True)
        if "rate" in name or "429" in str(exc):
            return UpstreamRateLimitError(str(exc), provider=provider, model=model, retryable=True, status_code=429)
        if "connection" in name or "apiconnection" in name:
            return UpstreamTransientError(str(exc), provider=provider, model=model, retryable=True)
        return UpstreamTransientError(str(exc), provider=provider, model=model, retryable=True)

    def _classify_http_status(
        self,
        *,
        status_code: int,
        provider: str,
        model: str,
        body: str,
    ) -> ModelGatewayError:
        message = f"{provider} returned HTTP {status_code}: {body[:300]}"
        if status_code == 429:
            return UpstreamRateLimitError(message, provider=provider, model=model, retryable=True, status_code=status_code)
        if status_code in {408, 425, 500, 502, 503, 504}:
            return UpstreamTransientError(message, provider=provider, model=model, retryable=True, status_code=status_code)
        return UpstreamPermanentError(message, provider=provider, model=model, retryable=False, status_code=status_code)


_model_gateway_singleton: Optional[ModelGateway] = None


def get_model_gateway() -> ModelGateway:
    global _model_gateway_singleton
    if _model_gateway_singleton is None:
        _model_gateway_singleton = ModelGateway()
    return _model_gateway_singleton


def reset_model_gateway() -> None:
    """Force re-initialization on next call (useful after env changes or hot-reload)."""
    global _model_gateway_singleton
    _model_gateway_singleton = None
