from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Optional

from config import MODEL_METRICS

from config.settings import get_settings

settings = get_settings()
PRICING_VERSION = settings.pricing_version
USD_TO_INR = settings.inr_to_usd_rate

# ── Canonical provider cost table (USD per 1M tokens) ─────────────────────────
# Source: official provider pricing pages, June 2026.
# input_per_1m / output_per_1m
PROVIDER_COSTS_USD_PER_1M: dict[str, tuple[float, float]] = {
    # Groq (Llama 3.3 70B)
    "groq-llama-3":            (0.59,  0.79),
    "groq-llama-3-70b":        (0.59,  0.79),
    # Groq (Llama 3.1 8B — economy tier for STARTER)
    "groq-llama-3-8b":         (0.05,  0.08),
    # Google Gemini 2.0 Flash
    "google-gemini-flash":     (0.075, 0.30),
    # Google Gemini 2.5 Pro
    "google-gemini-pro":       (1.25,  10.00),
    # Anthropic Claude Haiku 3.5
    "anthropic-claude-haiku":  (0.25,  1.25),
    "claude-3-haiku-20240307": (0.25,  1.25),
    # Anthropic Claude Sonnet 4.5
    "anthropic-claude-sonnet": (3.00, 15.00),
    # OpenAI GPT-4o Mini
    "openai-gpt4o-mini":       (0.15,  0.60),
    # OpenAI GPT-4o
    "openai-gpt4o":            (5.00, 15.00),
    # OpenAI GPT-5 Mini
    "openai-gpt5-mini":        (0.40,  1.60),
    # OpenAI GPT-5
    "openai-gpt5":             (10.00, 40.00),
    # Fallback / unknown
    "default":                 (1.00,  3.00),
}

# ── Startup pricing audit ─────────────────────────────────────────────────────
# Models where output is significantly more expensive than input.
# If the OUTPUT override is absent the system uses the blended rate, which
# dramatically under-charges for output-heavy workloads (code generation, etc.).
#
#  claude-3-5-sonnet-20241022: blended=$3  vs  real output=$15  → 5× under-charge
#  gpt-4o:                     blended=$5  vs  real output=$10  → 2× under-charge
#  gemini-1.5-flash:           blended=$0.35 vs real output=$0.30 (cheap, OK)
#
# Set PRICING_AUDIT_STRICT=true to raise on missing overrides (CI enforcement).
_HIGH_OUTPUT_RATIO_MODELS: list[tuple[str, float]] = [
    # (model_name, blended_rate)  — only models where output >> blended
    ("claude-3-5-sonnet-20241022", 3.00),
    ("gpt-4o",                     5.00),
    ("gpt-4",                     30.00),
    ("gemini-1.5-pro",             7.00),
]

def _audit_pricing_overrides() -> None:
    """Warn if output-heavy models are missing explicit OUTPUT price overrides."""
    import re as _re
    missing = []
    for model, blended in _HIGH_OUTPUT_RATIO_MODELS:
        key = _re.sub(r"[^a-zA-Z0-9]+", "_", model.strip()).strip("_").upper()
        env_key = f"PRICE_{key}_OUTPUT_USD_PER_1M"
        if not get_settings().get_env(env_key):
            missing.append((model, blended, env_key))

    if missing:
        import logging as _logging
        _audit_log = _logging.getLogger(__name__)
        for model, blended, env_key in missing:
            _audit_log.critical(
                "PRICING AUDIT: %s is using blended rate $%.2f/1M for output. "
                "Real output rate may be up to 5x higher. "
                "Set %s=<real_rate> to prevent margin bleed.",
                model, blended, env_key,
            )
        if get_settings().pricing_audit_strict:
            raise RuntimeError(
                f"PRICING_AUDIT_STRICT=true: {len(missing)} model(s) missing OUTPUT price overrides. "
                f"Set the PRICE_*_OUTPUT_USD_PER_1M env vars before deploying."
            )

_audit_pricing_overrides()   # Runs once at import time (startup log)



def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _env_key_for_model(model: str) -> str:
    # llama-3.1-8b-instant -> LLAMA_3_1_8B_INSTANT
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", (model or "").strip()).strip("_").upper()
    return cleaned or "UNKNOWN_MODEL"


@dataclass(frozen=True)
class ModelPricing:
    model: str
    input_usd_per_1m: float
    output_usd_per_1m: float
    pricing_version: str = PRICING_VERSION
    currency: str = "USD"

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "currency": self.currency,
            "pricing_version": self.pricing_version,
            "input_usd_per_1m": self.input_usd_per_1m,
            "output_usd_per_1m": self.output_usd_per_1m,
            "usd_to_inr": USD_TO_INR,
        }


def get_model_pricing(model: str) -> ModelPricing:
    """
    Return per-1M token pricing for a model.

    Supports env overrides:
      PRICE_<MODELKEY>_INPUT_USD_PER_1M
      PRICE_<MODELKEY>_OUTPUT_USD_PER_1M
    Falls back to config.MODEL_METRICS[model]["cost"] as a blended rate.
    """
    model_id = (model or "").strip()
    metrics = MODEL_METRICS.get(model_id) or {}
    blended = _safe_float(metrics.get("cost"), default=0.0)

    key = _env_key_for_model(model_id)
    input_override = get_settings().get_env(f"PRICE_{key}_INPUT_USD_PER_1M")
    output_override = get_settings().get_env(f"PRICE_{key}_OUTPUT_USD_PER_1M")

    input_rate = _safe_float(input_override, default=blended)
    output_rate = _safe_float(output_override, default=blended)
    if input_rate <= 0 and output_rate <= 0:
        # Sensible fallback if we have no pricing; keep non-negative.
        input_rate = max(0.0, blended)
        output_rate = max(0.0, blended)

    return ModelPricing(model=model_id, input_usd_per_1m=input_rate, output_usd_per_1m=output_rate)


def compute_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    pricing = get_model_pricing(model)
    prompt = max(0, int(prompt_tokens or 0))
    completion = max(0, int(completion_tokens or 0))
    cost = (prompt / 1_000_000.0) * pricing.input_usd_per_1m + (completion / 1_000_000.0) * pricing.output_usd_per_1m
    return round(cost, 8)


def compute_cost_inr(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    return round(compute_cost_usd(model, prompt_tokens, completion_tokens) * USD_TO_INR, 6)


def build_cost_breakdown(
    *,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    scope: str,
    provider: Optional[str] = None,
    latency_ms: Optional[int] = None,
) -> dict[str, Any]:
    pricing = get_model_pricing(model)
    prompt = max(0, int(prompt_tokens or 0))
    completion = max(0, int(completion_tokens or 0))
    total = prompt + completion
    cost_usd = compute_cost_usd(model, prompt, completion)
    cost_inr = compute_cost_inr(model, prompt, completion)
    payload: dict[str, Any] = {
        "scope": scope,
        "provider": provider or "",
        "model": model,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "cost_usd": cost_usd,
        "cost_inr": cost_inr,
        "pricing": pricing.to_dict(),
    }
    if latency_ms is not None:
        payload["latency_ms"] = int(latency_ms)
    return payload



def compute_provider_cost_usd(
    provider_id: str,
    input_tokens: int,
    output_tokens: int,
) -> float:
    """
    Compute cost using the canonical provider cost table.
    Falls back to model-level pricing if provider_id not found.
    """
    rates = PROVIDER_COSTS_USD_PER_1M.get(provider_id, PROVIDER_COSTS_USD_PER_1M["default"])
    inp = max(0, int(input_tokens or 0))
    out = max(0, int(output_tokens or 0))
    return round((inp / 1_000_000.0) * rates[0] + (out / 1_000_000.0) * rates[1], 8)


def compute_plan_monthly_cost_usd(
    plan_code: str,
    avg_input_tokens: int = 1_000,
    avg_output_tokens: int = 500,
) -> dict[str, Any]:
    """
    Estimate the total AI cost per user per month for a given plan,
    using the plan's routing mix and average message token counts.

    Returns a breakdown dict with per-provider costs and totals.
    """
    from services.plan_config import get_routing_mix, get_quotas, get_plan_pricing

    mix     = get_routing_mix(plan_code)
    quotas  = get_quotas(plan_code)
    pricing = get_plan_pricing(plan_code)
    msgs    = quotas.messages_per_month

    breakdown: dict[str, Any] = {}
    total_cost_usd = 0.0

    for provider_id, weight in mix.items():
        provider_msgs   = msgs * weight
        provider_input  = provider_msgs * avg_input_tokens
        provider_output = provider_msgs * avg_output_tokens
        rates           = PROVIDER_COSTS_USD_PER_1M.get(provider_id, PROVIDER_COSTS_USD_PER_1M["default"])
        cost_usd        = (provider_input / 1_000_000.0) * rates[0] + (provider_output / 1_000_000.0) * rates[1]
        total_cost_usd += cost_usd
        breakdown[provider_id] = {
            "weight_pct":     round(weight * 100, 1),
            "messages":       round(provider_msgs),
            "input_tokens":   round(provider_input),
            "output_tokens":  round(provider_output),
            "rate_input_per_1m":  rates[0],
            "rate_output_per_1m": rates[1],
            "cost_usd":       round(cost_usd, 4),
            "cost_inr":       round(cost_usd * USD_TO_INR, 2),
        }

    total_cost_inr  = round(total_cost_usd * USD_TO_INR, 2)
    revenue_inr     = pricing.price_inr
    margin_inr      = round(revenue_inr - total_cost_inr, 2)
    margin_pct      = round((margin_inr / revenue_inr * 100) if revenue_inr > 0 else 100.0, 1)

    return {
        "plan":              plan_code,
        "messages_per_month": msgs,
        "avg_input_tokens":  avg_input_tokens,
        "avg_output_tokens": avg_output_tokens,
        "provider_breakdown": breakdown,
        "total_ai_cost_usd": round(total_cost_usd, 4),
        "total_ai_cost_inr": total_cost_inr,
        "revenue_inr":       revenue_inr,
        "margin_inr":        margin_inr,
        "margin_pct":        margin_pct,
        "target_margin_pct": pricing.target_margin_pct,
        "margin_ok":         margin_pct >= (pricing.target_margin_pct - 10),
    }
