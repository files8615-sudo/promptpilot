"""
services/provider_health_check.py
────────────────────────────────────
Startup provider key validation — cryptographic ping, not string inspection.

Called once during the FastAPI lifespan *after* LLMService is initialised.
Each enabled provider receives a minimal, cheap API call to verify the key
is live and not revoked/expired/rate-limited.

Design principles:
  - Non-blocking: failures are logged, not fatal (circuit breakers handle
    runtime degradation; startup should not refuse to boot over one provider)
  - Cheap: uses the smallest possible API call per provider
      Groq    → models.list() (no tokens consumed)
      OpenAI  → models.list() (no tokens consumed)
      Anthropic → messages.count_tokens() with 1-token input
      Gemini  → GET /models (no tokens consumed)
  - Concurrent: all provider pings fire in parallel; total startup overhead
    is bounded by the slowest single provider (typically <2s)
  - Timeout: each ping has a hard 8-second timeout to avoid blocking startup
  - Result: returns a ProviderHealthReport with per-provider status so the
    startup banner can surface actionable warnings
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

_PING_TIMEOUT_SECONDS = float(os.getenv("PROVIDER_PING_TIMEOUT_SECONDS", "8.0"))


@dataclass
class ProviderPingResult:
    provider:    str
    available:   bool          # key passed static check (length/prefix)
    reachable:   bool          # live API call succeeded
    latency_ms:  Optional[int] # round-trip ms, None if not attempted
    error:       Optional[str] # human-readable failure reason
    warning:     Optional[str] # non-fatal advisory (e.g. low quota)


@dataclass
class ProviderHealthReport:
    results: list[ProviderPingResult] = field(default_factory=list)

    @property
    def all_available_reachable(self) -> bool:
        return all(r.reachable for r in self.results if r.available)

    @property
    def any_reachable(self) -> bool:
        return any(r.reachable for r in self.results)

    def log_summary(self) -> None:
        logger.info("── Provider Key Validation ──────────────────────────")
        for r in self.results:
            if not r.available:
                logger.info("  %-12s  NOT CONFIGURED (key absent/placeholder)", r.provider)
            elif r.reachable:
                logger.info("  %-12s  ✓ LIVE  (%dms)", r.provider, r.latency_ms or 0)
            else:
                logger.warning("  %-12s  ✗ UNREACHABLE — %s", r.provider, r.error or "unknown error")
        logger.info("────────────────────────────────────────────────────")
        if not self.any_reachable:
            logger.critical(
                "STARTUP WARNING: No LLM provider could be reached. "
                "Check your API keys in .env.production. "
                "The service will start but ALL inference requests will fail."
            )


# ── Per-provider ping implementations ─────────────────────────────────────────

async def _ping_groq() -> ProviderPingResult:
    """List Groq models — zero token cost, confirms key is live."""
    key = os.getenv("GROQ_API_KEY", "")
    provider = "groq"

    if not (key and not key.startswith(("your_", "replace_", "gsk_live_replace")) and len(key) > 20):
        return ProviderPingResult(provider=provider, available=False, reachable=False,
                                   latency_ms=None, error=None, warning=None)
    t0 = time.monotonic()
    try:
        from groq import AsyncGroq
        client = AsyncGroq(api_key=key)
        await asyncio.wait_for(client.models.list(), timeout=_PING_TIMEOUT_SECONDS)
        return ProviderPingResult(
            provider=provider, available=True, reachable=True,
            latency_ms=int((time.monotonic() - t0) * 1000), error=None, warning=None,
        )
    except asyncio.TimeoutError:
        return ProviderPingResult(provider=provider, available=True, reachable=False,
                                   latency_ms=None, error=f"timeout after {_PING_TIMEOUT_SECONDS}s", warning=None)
    except Exception as exc:
        err = str(exc)
        # Classify common failure modes for actionable error messages
        if "401" in err or "invalid_api_key" in err.lower() or "authentication" in err.lower():
            err = "401 Invalid API key — key is malformed or revoked"
        elif "429" in err or "rate_limit" in err.lower():
            err = "429 Rate limited at startup — key is valid but quota exhausted"
        elif "403" in err:
            err = "403 Forbidden — key may lack required scopes"
        return ProviderPingResult(provider=provider, available=True, reachable=False,
                                   latency_ms=None, error=err, warning=None)


async def _ping_openai() -> ProviderPingResult:
    """List OpenAI models — zero token cost, confirms key is live."""
    key = os.getenv("OPENAI_API_KEY", "")
    provider = "openai"

    if not (key and not key.startswith(("your_", "replace_", "sk-your")) and len(key) > 20):
        return ProviderPingResult(provider=provider, available=False, reachable=False,
                                   latency_ms=None, error=None, warning=None)
    t0 = time.monotonic()
    try:
        from openai import AsyncOpenAI
        client = AsyncOpenAI(api_key=key)
        await asyncio.wait_for(client.models.list(), timeout=_PING_TIMEOUT_SECONDS)
        return ProviderPingResult(
            provider=provider, available=True, reachable=True,
            latency_ms=int((time.monotonic() - t0) * 1000), error=None, warning=None,
        )
    except asyncio.TimeoutError:
        return ProviderPingResult(provider=provider, available=True, reachable=False,
                                   latency_ms=None, error=f"timeout after {_PING_TIMEOUT_SECONDS}s", warning=None)
    except Exception as exc:
        err = str(exc)
        if "401" in err or "invalid_api_key" in err.lower():
            err = "401 Invalid API key — key is malformed or revoked"
        elif "429" in err or "rate_limit" in err.lower():
            err = "429 Rate limited at startup — key valid but quota exhausted"
        elif "insufficient_quota" in err.lower():
            err = "402 Insufficient quota — billing is not active on this OpenAI account"
        return ProviderPingResult(provider=provider, available=True, reachable=False,
                                   latency_ms=None, error=err, warning=None)


async def _ping_anthropic() -> ProviderPingResult:
    """
    Count tokens on a trivial 1-word message. This is the cheapest Anthropic
    API call that requires a valid, live key (no tokens are generated).
    """
    key = os.getenv("ANTHROPIC_API_KEY", "")
    provider = "anthropic"

    if not (key and not key.startswith(("your_", "replace_", "sk-ant-your")) and len(key) > 20):
        return ProviderPingResult(provider=provider, available=False, reachable=False,
                                   latency_ms=None, error=None, warning=None)
    t0 = time.monotonic()
    try:
        import httpx
        async with httpx.AsyncClient(timeout=_PING_TIMEOUT_SECONDS) as client:
            resp = await client.post(
                "https://api.anthropic.com/v1/messages/count_tokens",
                headers={
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": "claude-3-5-sonnet-20241022",
                    "messages": [{"role": "user", "content": "hi"}],
                },
            )
        latency_ms = int((time.monotonic() - t0) * 1000)
        if resp.status_code == 200:
            return ProviderPingResult(provider=provider, available=True, reachable=True,
                                       latency_ms=latency_ms, error=None, warning=None)
        body = resp.text[:200]
        if resp.status_code == 401:
            err = "401 Invalid API key — key is revoked or malformed"
        elif resp.status_code == 403:
            err = "403 Forbidden — key lacks required permissions"
        elif resp.status_code == 429:
            err = f"429 Rate limited (key is valid but quota hit)"
        else:
            err = f"HTTP {resp.status_code}: {body}"
        return ProviderPingResult(provider=provider, available=True, reachable=False,
                                   latency_ms=latency_ms, error=err, warning=None)
    except asyncio.TimeoutError:
        return ProviderPingResult(provider=provider, available=True, reachable=False,
                                   latency_ms=None, error=f"timeout after {_PING_TIMEOUT_SECONDS}s", warning=None)
    except Exception as exc:
        return ProviderPingResult(provider=provider, available=True, reachable=False,
                                   latency_ms=None, error=str(exc)[:120], warning=None)


async def _ping_gemini() -> ProviderPingResult:
    """List Gemini models via REST — zero token cost."""
    key = os.getenv("GEMINI_API_KEY", "")
    provider = "gemini"

    if not (key and not key.startswith(("your_", "replace_", "AIza_replace")) and len(key) > 20):
        return ProviderPingResult(provider=provider, available=False, reachable=False,
                                   latency_ms=None, error=None, warning=None)
    t0 = time.monotonic()
    try:
        import httpx
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}&pageSize=1"
        async with httpx.AsyncClient(timeout=_PING_TIMEOUT_SECONDS) as client:
            resp = await client.get(url)
        latency_ms = int((time.monotonic() - t0) * 1000)
        if resp.status_code == 200:
            return ProviderPingResult(provider=provider, available=True, reachable=True,
                                       latency_ms=latency_ms, error=None, warning=None)
        if resp.status_code == 400 and "API_KEY_INVALID" in resp.text:
            err = "400 API_KEY_INVALID — key is revoked or never activated"
        elif resp.status_code == 403:
            err = "403 Forbidden — Gemini API not enabled for this project"
        elif resp.status_code == 429:
            err = "429 Quota exceeded — key is valid but rate-limited"
        else:
            err = f"HTTP {resp.status_code}: {resp.text[:120]}"
        return ProviderPingResult(provider=provider, available=True, reachable=False,
                                   latency_ms=latency_ms, error=err, warning=None)
    except asyncio.TimeoutError:
        return ProviderPingResult(provider=provider, available=True, reachable=False,
                                   latency_ms=None, error=f"timeout after {_PING_TIMEOUT_SECONDS}s", warning=None)
    except Exception as exc:
        return ProviderPingResult(provider=provider, available=True, reachable=False,
                                   latency_ms=None, error=str(exc)[:120], warning=None)


# ── Public entry point ─────────────────────────────────────────────────────────

async def validate_provider_keys() -> ProviderHealthReport:
    """
    Run all provider pings concurrently. Returns a ProviderHealthReport.

    Call from FastAPI lifespan after LLMService is initialised:

        from services.provider_health_check import validate_provider_keys
        report = await validate_provider_keys()
        report.log_summary()
    """
    pings = await asyncio.gather(
        _ping_groq(),
        _ping_openai(),
        _ping_anthropic(),
        _ping_gemini(),
        return_exceptions=False,
    )
    report = ProviderHealthReport(results=list(pings))
    return report
