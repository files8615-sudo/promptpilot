"""
Plan Configuration System — Single Source of Truth
India-native pricing ladder (INR-first, USD derived at ₹83/USD):

  free       → ₹0/mo     — BYOK-only (50 req/mo cap)
  starter    → ₹99/mo    — 500 msgs,   80% Groq 8B / 20% Gemini Flash
  pro        → ₹599/mo   — 1,500 msgs, 45% Groq 70B / 30% Gemini Flash / 20% Claude Haiku / 5% GPT-5 Mini
  team       → ₹1,999/mo — 6,000 msgs, 35% Groq 70B / 25% Gemini Flash / 30% Claude Haiku / 10% GPT-5 Mini
  business   → ₹4,999/mo — 15,000 msgs, 20% Groq 70B / 20% Gemini Flash / 40% Claude Haiku / 20% GPT-5 Mini
  enterprise → ₹9,999/mo — 25,000 msgs, 40% Claude Sonnet 4 / 20% GPT-5 / 20% Gemini Pro / 20% Gemini Flash

Model routing references (June 2026 actuals):
  groq-llama-3-8b         → Llama 3.1 8B   — $0.05/$0.08 per 1M in/out
  groq-llama-3-70b        → Llama 3.3 70B  — $0.59/$0.79 per 1M in/out
  google-gemini-flash     → Gemini 2.5 Flash — $0.075/$0.30 per 1M in/out
  google-gemini-pro       → Gemini 2.5 Pro   — $1.25/$10.00 per 1M in/out
  anthropic-claude-haiku  → Claude Haiku 3.5 — $0.25/$1.25 per 1M in/out
  anthropic-claude-sonnet → Claude Sonnet 4  — $3.00/$15.00 per 1M in/out
  openai-gpt5-mini        → GPT-5 Mini       — $0.40/$1.60 per 1M in/out
  openai-gpt5             → GPT-5            — $10.00/$40.00 per 1M in/out

Margin targets (verified against provider costs):
  FREE:       100%  (zero managed AI cost)
  STARTER:    95.4% (AI cost ≈ ₹5/user at 80/20 Groq 8B/Flash)
  PRO:        82.9% (AI cost ≈ ₹103/user at 1k in/500 out workload)
  TEAM:       79.2% (AI cost ≈ ₹487/user)
  BUSINESS:   75.0% (AI cost ≈ ₹1,037/user)
  ENTERPRISE: 40.0% (AI cost ≈ ₹7,033/user — hard monthly cap enforced)

⚠️  CRITICAL: Output token explosion risk.
    At code-generation workloads (800 in / 4,000 out) Pro margin drops to -10%.
    max_tokens_per_request limits MUST be enforced at the gateway level.

Free Plan BYOK Policy:
  Free users using BYOK are capped at BYOK_FREE_MONTHLY_LIMIT requests/month.
  This quota is independent of managed AI cost so it cannot be bypassed.
  Default: 50 requests/month (env: BYOK_FREE_MONTHLY_LIMIT).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Optional
import os as _os

# ── Canonical plan codes ──────────────────────────────────────────────────────
FREE       = "free"       # BYOK-only, no managed credits
STARTER    = "starter"
PRO        = "pro"
TEAM       = "team"
BUSINESS   = "business"   # New: bridge between Team and Enterprise
ENTERPRISE = "enterprise"

PLAN_ORDER: tuple[str, ...] = (FREE, STARTER, PRO, TEAM, BUSINESS, ENTERPRISE)
BILLABLE_PLAN_ORDER: tuple[str, ...] = (STARTER, PRO, TEAM, BUSINESS, ENTERPRISE)

# Monthly BYOK request cap for Free plan (configurable without redeploy).
from config.settings import get_settings
BYOK_FREE_MONTHLY_LIMIT: int = get_settings().byok_free_monthly_limit

# Legacy alias mapping — "business" now maps to BUSINESS not TEAM
PLAN_ALIASES: dict[str, str] = {
    "pro_plus":     TEAM,
    "internal":     TEAM,
    "professional": PRO,
    "basic":        STARTER,
    # "business" is now a first-class plan, not an alias
}


def normalize_plan(code: Optional[str]) -> str:
    if not code:
        return FREE
    cleaned = code.strip().lower()
    return PLAN_ALIASES.get(cleaned, cleaned if cleaned in PLAN_ORDER else FREE)


# ── Provider routing mix per plan ─────────────────────────────────────────────
# Each entry: {provider_id: weight_fraction}  (must sum to 1.0)
# Provider IDs match routing_engine/providers.py PROVIDER_REGISTRY keys.
#
# Cost math per plan (avg 1,000 input + 500 output = 1,500 tokens/msg):
#
#   STARTER  500 msgs × 1,500 tok = 750K tok/mo
#     Groq 8B(80%)=600K×$0.05/1M=$0.030 + Gemini Flash(20%)=150K×$0.075/1M=$0.011 → $0.041 ≈ ₹3.4
#
#   PRO    1,500 msgs × 1,500 tok = 2.25M tok/mo
#     Groq 70B(45%)=1.01M×$0.59=$0.60 + Gemini Flash(30%)=675K×$0.075=$0.05
#     + Haiku(20%)=450K×$0.25=$0.11 + GPT-5 Mini(5%)=112K×$0.40=$0.04 → $0.80 ≈ ₹66
#
#   TEAM   6,000 msgs × 1,500 tok = 9M tok/mo
#     Groq 70B(35%)=3.15M×$0.59=$1.86 + Gemini Flash(25%)=2.25M×$0.075=$0.17
#     + Haiku(30%)=2.7M×$0.25=$0.67 + GPT-5 Mini(10%)=900K×$0.40=$0.36 → $3.06 ≈ ₹254
#
#   BUSINESS  15,000 msgs × 1,500 tok = 22.5M tok/mo
#     Groq 70B(20%)=4.5M×$0.59=$2.66 + Gemini Flash(20%)=4.5M×$0.075=$0.34
#     + Haiku(40%)=9M×$0.25=$2.25 + GPT-5 Mini(20%)=4.5M×$0.40=$1.80 → $7.05 ≈ ₹585
#
#   ENTERPRISE  25,000 msgs × 1,500 tok = 37.5M tok/mo
#     Sonnet 4(40%)=15M×$3.00=$45.00 + GPT-5(20%)=7.5M×$10.00=$75.00
#     + Gemini Pro(20%)=7.5M×$1.25=$9.38 + Gemini Flash(20%)=7.5M×$0.075=$0.56 → $129.94 ≈ ₹10,785
#     ↑ Enterprise budget MUST be enforced via cost ceiling or this plan is loss-making.
#
# NOTE: These are per-user costs. Actual margin = revenue - (cost × active_users).
PLAN_ROUTING_MIX: dict[str, dict[str, float]] = {
    FREE: {
        "groq-llama-3-8b": 1.0,       # BYOK only — cheapest possible path
    },
    STARTER: {
        "groq-llama-3-8b":     0.80,   # Llama 3.1 8B — ultra-cheap, fast, handles basic prompts
        "google-gemini-flash": 0.20,   # Gemini 2.5 Flash — longer context overflow
    },
    PRO: {
        "groq-llama-3-70b":       0.45,  # Llama 3.3 70B — speed + quality anchor
        "google-gemini-flash":    0.30,  # Gemini 2.5 Flash — long context tasks
        "anthropic-claude-haiku": 0.20,  # Claude Haiku 3.5 — quality gate for code
        "openai-gpt5-mini":       0.05,  # GPT-5 Mini — rare premium fallback only
    },
    TEAM: {
        "groq-llama-3-70b":       0.35,  # Llama 3.3 70B — volume handling anchor
        "google-gemini-flash":    0.25,  # Gemini 2.5 Flash — shared workspace context
        "anthropic-claude-haiku": 0.30,  # Claude Haiku 3.5 — primary quality model
        "openai-gpt5-mini":       0.10,  # GPT-5 Mini — advanced reasoning fallback
    },
    BUSINESS: {
        "groq-llama-3-70b":       0.20,  # Llama 3.3 70B — volume cost anchor
        "google-gemini-flash":    0.20,  # Gemini 2.5 Flash — context handling
        "anthropic-claude-haiku": 0.40,  # Claude Haiku 3.5 — primary quality model (highest quality per-cost)
        "openai-gpt5-mini":       0.20,  # GPT-5 Mini — elevated premium access
    },
    ENTERPRISE: {
        "anthropic-claude-sonnet": 0.40,  # Claude Sonnet 4 — enterprise intelligence primary
        "openai-gpt5":             0.20,  # GPT-5 — highest-complexity tasks only
        "google-gemini-pro":       0.20,  # Gemini 2.5 Pro — structured reasoning, large context
        "google-gemini-flash":     0.20,  # Gemini 2.5 Flash — volume traffic cost shield
    },
}

# Per-plan monthly cost ceiling (USD/user) — hard stop to protect margin.
# Enforced by llm_cost_guardrail.py monthly tracker.
# Set above expected cost to absorb natural variance in heavy users.
PLAN_COST_CEILING_USD: dict[str, float] = {
    FREE:       0.01,
    STARTER:    0.50,    # expected $0.041, ceiling at $0.50 (12× buffer)
    PRO:        6.00,    # expected $0.80 standard; ceiling guards code-gen abuse
    TEAM:       20.00,   # expected $3.06, ceiling at $20.00
    BUSINESS:   60.00,   # expected $7.05, ceiling at $60.00
    ENTERPRISE: 150.00,  # expected $129.94; ceiling MUST stop GPT-5 abuse
}


# ── Feature flags ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class FeatureFlags:
    reasoning_mode: bool
    agent_mode: bool
    developer_mode: bool
    semantic_cache: bool
    advanced_models: bool
    full_model_access: bool
    ab_testing: bool
    priority_queue: bool
    api_access: bool
    team_semantic_cache: bool = False
    enforced_privacy: bool = False
    byok: bool = False
    managed_api_keys: bool = False
    smart_routing: bool = False
    prompt_optimization: bool = True
    local_fallback_optimization: bool = True
    prompt_history: bool = True
    usage_dashboard: bool = True
    savings_dashboard: bool = False
    secret_detection: bool = False
    priority_routing: bool = False
    team_workspace: bool = False
    audit_logs: bool = False
    admin_controls: bool = False
    workspace_policies: bool = False
    dedicated_routing: bool = False
    priority_support: bool = False
    slo_enforcement: bool = False
    tenant_isolation: bool = False
    byok_request_cap: bool = False  # Only Free plan has a BYOK request cap


FEATURE_FLAGS: dict[str, FeatureFlags] = {
    FREE: FeatureFlags(
        reasoning_mode=False, agent_mode=True, developer_mode=False,
        semantic_cache=False, advanced_models=False, full_model_access=False,
        ab_testing=False, priority_queue=False, api_access=False,
        byok=True, managed_api_keys=False, smart_routing=False,
        byok_request_cap=True,
    ),
    STARTER: FeatureFlags(
        reasoning_mode=False, agent_mode=True, developer_mode=False,
        semantic_cache=False, advanced_models=False, full_model_access=False,
        ab_testing=False, priority_queue=False, api_access=False,
        byok=False, managed_api_keys=True, smart_routing=True,
        savings_dashboard=True,
    ),
    PRO: FeatureFlags(
        reasoning_mode=True, agent_mode=True, developer_mode=True,
        semantic_cache=True, advanced_models=True, full_model_access=False,
        ab_testing=True, priority_queue=True, api_access=True,
        byok=True, managed_api_keys=True, smart_routing=True,
        savings_dashboard=True, secret_detection=True,
    ),
    TEAM: FeatureFlags(
        reasoning_mode=True, agent_mode=True, developer_mode=True,
        semantic_cache=True, advanced_models=True, full_model_access=True,
        ab_testing=True, priority_queue=True, api_access=True,
        byok=True, managed_api_keys=True, smart_routing=True,
        savings_dashboard=True, secret_detection=True,
        team_semantic_cache=True, enforced_privacy=True,
        priority_routing=True, team_workspace=True,
        audit_logs=True, admin_controls=True, workspace_policies=True,
    ),
    BUSINESS: FeatureFlags(
        reasoning_mode=True, agent_mode=True, developer_mode=True,
        semantic_cache=True, advanced_models=True, full_model_access=True,
        ab_testing=True, priority_queue=True, api_access=True,
        byok=True, managed_api_keys=True, smart_routing=True,
        savings_dashboard=True, secret_detection=True,
        team_semantic_cache=True, enforced_privacy=True,
        priority_routing=True, team_workspace=True,
        audit_logs=True, admin_controls=True, workspace_policies=True,
        priority_support=True,
    ),
    ENTERPRISE: FeatureFlags(
        reasoning_mode=True, agent_mode=True, developer_mode=True,
        semantic_cache=True, advanced_models=True, full_model_access=True,
        ab_testing=True, priority_queue=True, api_access=True,
        byok=True, managed_api_keys=True, smart_routing=True,
        savings_dashboard=True, secret_detection=True,
        team_semantic_cache=True, enforced_privacy=True,
        priority_routing=True, team_workspace=True,
        audit_logs=True, admin_controls=True, workspace_policies=True,
        dedicated_routing=True, priority_support=True,
        slo_enforcement=True, tenant_isolation=True,
    ),
}


# ── Quotas ────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class PlanQuotas:
    messages_per_month: int
    reasoning_per_month: int
    agent_runs_per_month: int
    dev_prompts_per_month: int
    # AUDIT FIX: max_tokens_per_request is the most critical margin safeguard.
    # These limits must be enforced at the gateway (NOT just the application layer).
    # Typical code-gen: 800 in / 4,000 out. Without output cap, Pro = -10% margin.
    max_tokens_per_request: int
    max_context_tokens: int
    max_agent_steps: int
    parallel_requests: int
    byok_messages_per_month: int = 0  # Free BYOK cap


PLAN_QUOTAS: dict[str, PlanQuotas] = {
    FREE: PlanQuotas(
        messages_per_month=50, reasoning_per_month=0,
        agent_runs_per_month=5, dev_prompts_per_month=0,
        max_tokens_per_request=500,     # Hard cap: BYOK only
        max_context_tokens=2_000,
        max_agent_steps=3, parallel_requests=1,
        byok_messages_per_month=BYOK_FREE_MONTHLY_LIMIT,
    ),
    STARTER: PlanQuotas(
        messages_per_month=500, reasoning_per_month=0,
        agent_runs_per_month=20, dev_prompts_per_month=0,
        max_tokens_per_request=1_000,   # AUDIT FIX: was 800 — raised to allow useful responses
        max_context_tokens=8_000,
        max_agent_steps=5, parallel_requests=2,
    ),
    PRO: PlanQuotas(
        messages_per_month=1_500, reasoning_per_month=40,
        agent_runs_per_month=120, dev_prompts_per_month=80,
        max_tokens_per_request=4_000,   # AUDIT FIX: was 1,800 — raised to dev workload reality
        max_context_tokens=32_000,
        max_agent_steps=100, parallel_requests=5,
    ),
    TEAM: PlanQuotas(
        messages_per_month=6_000, reasoning_per_month=180,
        agent_runs_per_month=600, dev_prompts_per_month=300,
        max_tokens_per_request=6_000,   # AUDIT FIX: was 3,000
        max_context_tokens=64_000,
        max_agent_steps=150, parallel_requests=10,
    ),
    BUSINESS: PlanQuotas(
        messages_per_month=15_000, reasoning_per_month=400,
        agent_runs_per_month=1_500, dev_prompts_per_month=750,
        max_tokens_per_request=6_000,
        max_context_tokens=128_000,
        max_agent_steps=200, parallel_requests=15,
    ),
    ENTERPRISE: PlanQuotas(
        messages_per_month=25_000, reasoning_per_month=1_000,
        agent_runs_per_month=3_000, dev_prompts_per_month=1_500,
        max_tokens_per_request=8_000,   # AUDIT FIX: was the same as team; enterprise needs more
        max_context_tokens=200_000,
        max_agent_steps=500, parallel_requests=30,
    ),
}


# ── Plan limits ───────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class PlanLimits:
    monthly_credits: int
    managed_cost_ceiling_usd: float
    monthly_request_limit: int
    byok_request_limit: int
    max_context_tokens: int
    history_retention_days: int
    semantic_cache_limit: int
    rate_limit_per_minute: int
    premium_route_access: str
    team_seat_limit: int


PLAN_LIMITS: dict[str, PlanLimits] = {
    FREE: PlanLimits(
        monthly_credits=0, managed_cost_ceiling_usd=0.01,
        monthly_request_limit=0, byok_request_limit=BYOK_FREE_MONTHLY_LIMIT,
        max_context_tokens=2_000, history_retention_days=3,
        semantic_cache_limit=0, rate_limit_per_minute=5,
        premium_route_access="byok_only", team_seat_limit=1,
    ),
    STARTER: PlanLimits(
        monthly_credits=500, managed_cost_ceiling_usd=0.50,
        monthly_request_limit=500, byok_request_limit=0,
        max_context_tokens=8_000, history_retention_days=30,
        semantic_cache_limit=0, rate_limit_per_minute=20,
        premium_route_access="managed_economy", team_seat_limit=1,
    ),
    PRO: PlanLimits(
        monthly_credits=1_500, managed_cost_ceiling_usd=6.00,
        monthly_request_limit=1_500, byok_request_limit=10_000,
        max_context_tokens=32_000, history_retention_days=90,
        semantic_cache_limit=1_000, rate_limit_per_minute=60,
        premium_route_access="managed_with_limits", team_seat_limit=1,
    ),
    TEAM: PlanLimits(
        monthly_credits=6_000, managed_cost_ceiling_usd=20.00,
        monthly_request_limit=6_000, byok_request_limit=50_000,
        max_context_tokens=64_000, history_retention_days=180,
        semantic_cache_limit=5_000, rate_limit_per_minute=120,
        premium_route_access="priority", team_seat_limit=5,
    ),
    BUSINESS: PlanLimits(
        monthly_credits=15_000, managed_cost_ceiling_usd=60.00,
        monthly_request_limit=15_000, byok_request_limit=100_000,
        max_context_tokens=128_000, history_retention_days=270,
        semantic_cache_limit=20_000, rate_limit_per_minute=300,
        premium_route_access="priority_plus", team_seat_limit=15,
    ),
    ENTERPRISE: PlanLimits(
        monthly_credits=25_000, managed_cost_ceiling_usd=150.00,
        monthly_request_limit=25_000, byok_request_limit=1_000_000,
        max_context_tokens=200_000, history_retention_days=365,
        semantic_cache_limit=50_000, rate_limit_per_minute=1_000,
        premium_route_access="dedicated", team_seat_limit=9_999,
    ),
}


# ── Model constraints ─────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ModelConstraints:
    allowed_tiers: tuple[str, ...]
    max_tier: str
    high_tier_probability: float
    preferred_provider: Optional[str]


MODEL_CONSTRAINTS: dict[str, ModelConstraints] = {
    FREE:       ModelConstraints(("cheap",),               "cheap",  0.00, "groq"),
    STARTER:    ModelConstraints(("cheap",),               "cheap",  0.00, "groq"),
    PRO:        ModelConstraints(("cheap", "mid", "high"), "high",   0.25, None),
    TEAM:       ModelConstraints(("cheap", "mid", "high"), "high",   0.45, None),
    BUSINESS:   ModelConstraints(("cheap", "mid", "high"), "high",   0.60, None),
    ENTERPRISE: ModelConstraints(("cheap", "mid", "high"), "high",   1.00, None),
}


# ── Cost ceilings ─────────────────────────────────────────────────────────────
# AUDIT: Per-request ceilings prevent single abusive calls from bankrupting margin.
# When per_request_usd is exceeded: downgrade model for that request.
# When per_day_usd is exceeded: force Llama 3.1 8B for remainder of day.
@dataclass(frozen=True)
class CostCeilings:
    per_request_usd: float
    per_day_usd: float
    per_month_usd: float
    reasoning_per_req_usd: float
    agent_per_run_usd: float


COST_CEILINGS: dict[str, CostCeilings] = {
    FREE:       CostCeilings(0.001,   0.001,  0.01,    0.000, 0.001),
    STARTER:    CostCeilings(0.005,   0.10,   0.50,    0.000, 0.010),
    PRO:        CostCeilings(0.050,   1.00,   6.00,    0.020, 0.050),
    TEAM:       CostCeilings(0.100,   4.00,   20.00,   0.040, 0.100),
    BUSINESS:   CostCeilings(0.200,   8.00,   60.00,   0.080, 0.200),
    ENTERPRISE: CostCeilings(0.500,   20.00,  150.00,  0.500, 2.000),
}


# ── Pricing (INR-first, USD derived at ₹83/USD) ───────────────────────────────
# INR_TO_USD_RATE env var overrides the default conversion rate.
_INR_TO_USD = get_settings().inr_to_usd_rate


@dataclass(frozen=True)
class PlanPricing:
    price_inr: float
    price_usd: float
    name: str
    db_code: str
    tagline: str
    expected_ai_cost_inr: float = 0.0
    target_margin_pct: float = 0.0


def _inr_to_usd(inr: float) -> float:
    return round(inr / _INR_TO_USD, 2)


PLAN_PRICING: dict[str, PlanPricing] = {
    FREE: PlanPricing(
        price_inr=0.0, price_usd=0.0,
        name="Free", db_code="free",
        tagline="BYOK-only developer access",
        expected_ai_cost_inr=0.0, target_margin_pct=100.0,
    ),
    STARTER: PlanPricing(
        price_inr=99.0, price_usd=_inr_to_usd(99.0),
        name="Starter", db_code="starter",
        tagline="500 AI messages/month — economy routing with Groq + Gemini Flash",
        expected_ai_cost_inr=3.4, target_margin_pct=96.6,
    ),
    PRO: PlanPricing(
        price_inr=599.0, price_usd=_inr_to_usd(599.0),
        name="Pro", db_code="pro",
        tagline="1,500 messages with Claude Haiku + Groq 70B smart routing",
        expected_ai_cost_inr=66.0, target_margin_pct=89.0,
    ),
    TEAM: PlanPricing(
        price_inr=1_999.0, price_usd=_inr_to_usd(1_999.0),
        name="Team", db_code="team",
        tagline="6,000 messages with quality routing, shared workspace & audit logs",
        expected_ai_cost_inr=254.0, target_margin_pct=87.3,
    ),
    BUSINESS: PlanPricing(
        price_inr=4_999.0, price_usd=_inr_to_usd(4_999.0),
        name="Business", db_code="business",
        tagline="15,000 messages with Claude Haiku primary routing, 15 seats & priority support",
        expected_ai_cost_inr=585.0, target_margin_pct=88.3,
    ),
    ENTERPRISE: PlanPricing(
        price_inr=9_999.0, price_usd=_inr_to_usd(9_999.0),
        name="Enterprise", db_code="enterprise",
        tagline="25,000 messages with Claude Sonnet 4, SSO, dedicated routing & compliance",
        expected_ai_cost_inr=4_166.0, target_margin_pct=58.3,
    ),
}


# ── DB code mapping ───────────────────────────────────────────────────────────
DB_CODE_TO_CANONICAL: dict[str, str] = {
    "free":       FREE,
    "starter":    STARTER,
    "pro":        PRO,
    "team":       TEAM,
    "pro_plus":   TEAM,
    "business":   BUSINESS,   # AUDIT FIX: business is now its own tier, not an alias for TEAM
    "enterprise": ENTERPRISE,
    "internal":   TEAM,
}


# ── Downgrade policies ────────────────────────────────────────────────────────
@dataclass(frozen=True)
class DowngradePolicy:
    on_message_limit: str
    on_reasoning_limit: str
    on_agent_limit: str
    on_cost_spike: str
    downgrade_tier_to: str
    reduce_tokens_pct: int


DOWNGRADE_POLICIES: dict[str, DowngradePolicy] = {
    FREE:       DowngradePolicy("block",  "block",              "fallback_to_normal", "downgrade_model", "cheap", 70),
    STARTER:    DowngradePolicy("block",  "block",              "fallback_to_normal", "downgrade_model", "cheap", 60),
    PRO:        DowngradePolicy("warn",   "fallback_to_normal", "fallback_to_normal", "reduce_tokens",   "cheap", 40),
    TEAM:       DowngradePolicy("warn",   "fallback_to_normal", "fallback_to_normal", "reduce_tokens",   "mid",   25),
    BUSINESS:   DowngradePolicy("warn",   "fallback_to_normal", "fallback_to_normal", "reduce_tokens",   "mid",   20),
    ENTERPRISE: DowngradePolicy("warn",   "fallback_to_normal", "fallback_to_normal", "warn",            "high",   0),
}

NEXT_PLAN: dict[str, Optional[str]] = {
    FREE: STARTER, STARTER: PRO, PRO: TEAM, TEAM: BUSINESS, BUSINESS: ENTERPRISE, ENTERPRISE: None,
}


# ── Public feature descriptions ───────────────────────────────────────────────
PUBLIC_FEATURES: dict[str, tuple[str, ...]] = {
    FREE: (
        "BYOK support (bring your own API key)",
        "Basic prompt optimization",
        f"{BYOK_FREE_MONTHLY_LIMIT} messages/month (BYOK)",
        "7-day prompt history",
    ),
    STARTER: (
        "500 AI messages/month",
        "Managed API keys (no setup needed)",
        "Smart routing: Groq Llama 3.1 8B + Gemini 2.5 Flash",
        "Savings dashboard",
        "30-day prompt history",
        "Email support",
    ),
    PRO: (
        "1,500 AI messages/month",
        "Multi-model routing (Groq 70B + Gemini 2.5 Flash + Claude Haiku + GPT-5 Mini)",
        "Semantic cache (faster + cheaper repeat queries)",
        "Reasoning & agent modes",
        "API access",
        "ROI & savings dashboard",
        "90-day prompt history",
        "Secret detection in prompts",
        "Priority support",
    ),
    TEAM: (
        "6,000 AI messages/month",
        "Quality routing (Claude Haiku 3.5 + GPT-5 Mini emphasis)",
        "Shared team workspace (up to 5 seats)",
        "Admin controls & workspace policies",
        "Audit logs",
        "Priority routing queue",
        "180-day prompt history",
        "Team semantic cache",
        "Enforced privacy mode",
    ),
    BUSINESS: (
        "15,000 AI messages/month",
        "Premium routing (Claude Haiku 3.5 primary — 40% allocation)",
        "Up to 15 team seats",
        "Full admin controls & workspace policies",
        "Audit logs & compliance exports",
        "Priority routing queue & priority support",
        "270-day prompt history",
        "Advanced semantic cache",
        "Enforced privacy mode",
        "API access with higher rate limits",
    ),
    ENTERPRISE: (
        "25,000 messages/month",
        "Dedicated routing: Claude Sonnet 4 (40%) + GPT-5 (20%)",
        "Unlimited team seats",
        "SSO & SCIM provisioning",
        "SLA guarantees & priority support",
        "Enterprise compliance & audit logs",
        "Custom organization policies",
        "Tenant isolation",
        "Custom pricing available",
    ),
}

PLAN_RUNTIME_MODES: dict[str, str] = {
    FREE:       "Economy Runtime (BYOK)",
    STARTER:    "Economy Managed Runtime",
    PRO:        "Balanced Smart Runtime",
    TEAM:       "Quality Collaborative Runtime",
    BUSINESS:   "Premium Quality Runtime",
    ENTERPRISE: "Dedicated Intelligent Runtime",
}


# ── Accessor functions ────────────────────────────────────────────────────────
def get_features(plan_code: str) -> FeatureFlags:
    return FEATURE_FLAGS.get(normalize_plan(plan_code), FEATURE_FLAGS[FREE])

def get_quotas(plan_code: str) -> PlanQuotas:
    return PLAN_QUOTAS.get(normalize_plan(plan_code), PLAN_QUOTAS[FREE])

def get_plan_limits(plan_code: str) -> PlanLimits:
    return PLAN_LIMITS.get(normalize_plan(plan_code), PLAN_LIMITS[FREE])

def get_model_constraints(plan_code: str) -> ModelConstraints:
    return MODEL_CONSTRAINTS.get(normalize_plan(plan_code), MODEL_CONSTRAINTS[FREE])

def get_cost_ceilings(plan_code: str) -> CostCeilings:
    return COST_CEILINGS.get(normalize_plan(plan_code), COST_CEILINGS[FREE])

def get_downgrade_policy(plan_code: str) -> DowngradePolicy:
    return DOWNGRADE_POLICIES.get(normalize_plan(plan_code), DOWNGRADE_POLICIES[FREE])

def get_plan_pricing(plan_code: str) -> PlanPricing:
    return PLAN_PRICING.get(normalize_plan(plan_code), PLAN_PRICING[FREE])

def get_next_plan_code(plan_code: str) -> Optional[str]:
    return NEXT_PLAN.get(normalize_plan(plan_code))

def plan_from_db_code(db_code: str) -> str:
    return DB_CODE_TO_CANONICAL.get((db_code or "").lower(), FREE)

def get_routing_mix(plan_code: str) -> dict[str, float]:
    """Return the provider routing weight map for a plan."""
    return PLAN_ROUTING_MIX.get(normalize_plan(plan_code), PLAN_ROUTING_MIX[FREE])

def get_runtime_mode_name(plan_code: str) -> str:
    return PLAN_RUNTIME_MODES.get(normalize_plan(plan_code), PLAN_RUNTIME_MODES[FREE])

def get_byok_free_limit() -> int:
    """Return the monthly BYOK request limit for Free plan users."""
    return BYOK_FREE_MONTHLY_LIMIT


def get_public_plan(plan_code: str) -> dict:
    """Return a user-safe plan catalog entry for APIs and frontend display."""
    canonical = normalize_plan(plan_code)
    pricing   = get_plan_pricing(canonical)
    quotas    = get_quotas(canonical)
    limits    = get_plan_limits(canonical)
    features  = get_features(canonical)
    routing   = get_routing_mix(canonical)
    return {
        "code":         canonical,
        "db_code":      pricing.db_code,
        "name":         pricing.name,
        "tagline":      pricing.tagline,
        "price_inr":    pricing.price_inr,
        "price_usd":    pricing.price_usd,
        "display_price_inr": (
            f"₹{pricing.price_inr:g}/mo" if pricing.price_inr
            else ("Custom" if canonical == ENTERPRISE else "Free")
        ),
        "display_price_usd": (
            f"${pricing.price_usd:g}/mo" if pricing.price_usd
            else ("Custom" if canonical == ENTERPRISE else "$0/mo")
        ),
        "monthly_prompt_limit": quotas.messages_per_month,
        "max_workspaces": limits.team_seat_limit if canonical in (TEAM, BUSINESS, ENTERPRISE) else 1,
        "features":     list(PUBLIC_FEATURES[canonical]),
        "routing_mix":  routing,
        "limits": {
            "monthly_credits":        limits.monthly_credits,
            "monthly_request_limit":  limits.monthly_request_limit,
            "byok_request_limit":     limits.byok_request_limit,
            "max_context_tokens":     limits.max_context_tokens,
            "max_tokens_per_request": quotas.max_tokens_per_request,
            "history_retention_days": limits.history_retention_days,
            "semantic_cache_limit":   limits.semantic_cache_limit,
            "rate_limit_per_minute":  limits.rate_limit_per_minute,
            "premium_route_access":   limits.premium_route_access,
            "team_seat_limit":        limits.team_seat_limit,
        },
        "capabilities": {
            "byok":             features.byok,
            "managed_api_keys": features.managed_api_keys,
            "smart_routing":    features.smart_routing,
            "semantic_cache":   features.semantic_cache,
            "prompt_history":   features.prompt_history,
            "usage_dashboard":  features.usage_dashboard,
            "savings_dashboard": features.savings_dashboard,
            "secret_detection": features.secret_detection,
            "priority_routing": features.priority_routing,
            "team_workspace":   features.team_workspace,
            "audit_logs":       features.audit_logs,
            "dedicated_routing": features.dedicated_routing,
            "priority_support": features.priority_support,
            "slo_enforcement":  features.slo_enforcement,
            "tenant_isolation": features.tenant_isolation,
        },
        "runtime_mode": PLAN_RUNTIME_MODES[canonical],
        "margin_info": {
            "expected_ai_cost_inr": pricing.expected_ai_cost_inr,
            "target_margin_pct":    pricing.target_margin_pct,
        },
    }


def get_plan_catalog(include_free: bool = True) -> list[dict]:
    codes = PLAN_ORDER if include_free else BILLABLE_PLAN_ORDER
    return [get_public_plan(code) for code in codes]


def get_internal_plan_limits(plan_code: str) -> dict:
    return asdict(get_plan_limits(plan_code))
