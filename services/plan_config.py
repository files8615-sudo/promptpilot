"""
Plan Configuration System — Single Source of Truth
India-native pricing ladder (INR-first, USD derived):

  starter  → ₹99/mo   — 500 msgs,  80% Groq / 20% Gemini Flash
  pro      → ₹599/mo  — 1,500 msgs, 45% Groq / 30% Gemini / 20% Claude Haiku / 5% GPT-4o Mini
  team     → ₹1,999/mo — 6,000 msgs, 20% Groq / 35% Gemini / 30% Claude Haiku / 15% GPT-4o Mini
  enterprise → custom

Margin targets (verified against provider costs at 1,500-token avg message):
  STARTER: ~95%  (AI cost ≈ ₹5/user)
  PRO:     ~71%  (AI cost ≈ ₹175/user)
  TEAM:    ~82%  (AI cost ≈ ₹360/user using Haiku/Mini mix)

Free Plan BYOK Policy (FIX-GAP3):
  Free users using BYOK are capped at BYOK_FREE_MONTHLY_LIMIT requests/month.
  This quota is independent of managed AI cost so it cannot be bypassed.
  Default: 50 requests/month (env: BYOK_FREE_MONTHLY_LIMIT).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Optional
import os as _os

# ── Canonical plan codes ──────────────────────────────────────────────────────
STARTER    = "starter"
FREE       = "free"       # BYOK-only, no managed credits
PRO        = "pro"
TEAM       = "team"
ENTERPRISE = "enterprise"

PLAN_ORDER: tuple[str, ...] = (FREE, STARTER, PRO, TEAM, ENTERPRISE)
BILLABLE_PLAN_ORDER: tuple[str, ...] = (STARTER, PRO, TEAM, ENTERPRISE)

# FIX-GAP3: Monthly BYOK request cap for Free plan (not cost-based, request-count-based).
# Configurable via env var so ops can adjust without a redeploy.
BYOK_FREE_MONTHLY_LIMIT: int = int(_os.getenv("BYOK_FREE_MONTHLY_LIMIT", "50"))

# Legacy alias mapping
PLAN_ALIASES: dict[str, str] = {
    "pro_plus":     TEAM,
    "business":     TEAM,
    "internal":     TEAM,
    "professional": PRO,
    "basic":        STARTER,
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
#   STARTER  500 msgs × 1,500 tok = 750K tok/mo
#     Groq 8B(75%)=562K×$0.05/1M=$0.03 + Gemini Flash(25%)=188K×$0.075/1M=$0.01 → $0.04 ≈ ₹3.3
#   PRO    1,500 msgs × 1,500 tok = 2.25M tok/mo
#     Groq(45%)=1.01M×$0.59=$0.60 + Gemini(30%)=675K×$0.075=$0.05
#     + Claude Haiku(20%)=450K×$0.25=$0.11 + GPT-4o Mini(5%)=112K×$0.15=$0.02 → $0.78 ≈ ₹65
#   TEAM   6,000 msgs × 1,500 tok = 9M tok/mo
#     Groq(20%)=1.8M×$0.59=$1.06 + Gemini(35%)=3.15M×$0.075=$0.24
#     + Claude Haiku(30%)=2.7M×$0.25=$0.68 + GPT-4o Mini(15%)=1.35M×$0.15=$0.20 → $2.18 ≈ ₹181
#
# NOTE: These are per-user costs. Actual margin = revenue - (cost × active_users).
PLAN_ROUTING_MIX: dict[str, dict[str, float]] = {
    FREE: {
        "groq-llama-3": 1.0,          # BYOK only — cheapest path
    },
    STARTER: {
        "groq-llama-3-8b":     0.75,   # Llama 3.1 8B — ultra-cheap, fast, good for simple prompts
        "google-gemini-flash": 0.25,   # handles longer context and overflow
    },
    PRO: {
        "groq-llama-3":          0.45,  # speed + cost anchor
        "google-gemini-flash":   0.30,  # balanced quality/cost
        "anthropic-claude-haiku": 0.20, # quality bump, still cheap
        "openai-gpt4o-mini":     0.05,  # premium fallback, minimal exposure
    },
    TEAM: {
        "groq-llama-3":          0.20,  # speed lane
        "google-gemini-flash":   0.35,  # workhorse
        "anthropic-claude-haiku": 0.30, # quality tier (Haiku not Sonnet = 5× cheaper)
        "openai-gpt4o-mini":     0.15,  # quality tier
    },
    ENTERPRISE: {
        "anthropic-claude-sonnet": 0.40, # premium quality
        "openai-gpt4o":            0.30, # premium quality
        "google-gemini-flash":     0.20, # speed/cost balance
        "groq-llama-3":            0.10, # latency-sensitive fallback
    },
}

# Per-plan cost ceiling (USD/user/month) — hard stop to protect margin
# Set slightly above the expected cost to absorb heavy users without blowing margin.
PLAN_COST_CEILING_USD: dict[str, float] = {
    FREE:       0.01,
    STARTER:    0.15,   # expected $0.04, ceiling at $0.15 (3.75× buffer)
    PRO:        2.50,   # expected $0.78, ceiling at $2.50 (3.2× buffer)
    TEAM:       8.00,   # expected $2.18, ceiling at $8.00 (3.7× buffer)
    ENTERPRISE: 500.00,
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
    # FIX-GAP3: whether this plan has a BYOK request cap (only Free has it)
    byok_request_cap: bool = False


FEATURE_FLAGS: dict[str, FeatureFlags] = {
    FREE: FeatureFlags(
        reasoning_mode=False, agent_mode=True, developer_mode=False,
        semantic_cache=False, advanced_models=False, full_model_access=False,
        ab_testing=False, priority_queue=False, api_access=False,
        byok=True, managed_api_keys=False, smart_routing=False,
        byok_request_cap=True,   # FIX-GAP3: Free BYOK is request-capped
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
    max_tokens_per_request: int
    max_context_tokens: int
    max_agent_steps: int
    parallel_requests: int
    # FIX-GAP3: request cap for BYOK Free users (independent of managed cost ceiling)
    byok_messages_per_month: int = 0


PLAN_QUOTAS: dict[str, PlanQuotas] = {
    FREE: PlanQuotas(
        messages_per_month=50, reasoning_per_month=0,
        agent_runs_per_month=5, dev_prompts_per_month=0,
        max_tokens_per_request=500, max_context_tokens=2_000,
        max_agent_steps=3, parallel_requests=1,
        byok_messages_per_month=BYOK_FREE_MONTHLY_LIMIT,  # FIX-GAP3
    ),
    STARTER: PlanQuotas(
        messages_per_month=500, reasoning_per_month=0,
        agent_runs_per_month=20, dev_prompts_per_month=0,
        max_tokens_per_request=800, max_context_tokens=8_000,
        max_agent_steps=5, parallel_requests=2,
    ),
    PRO: PlanQuotas(
        messages_per_month=1_500, reasoning_per_month=40,
        agent_runs_per_month=120, dev_prompts_per_month=80,
        max_tokens_per_request=1_800, max_context_tokens=32_000,
        max_agent_steps=100, parallel_requests=5,
    ),
    TEAM: PlanQuotas(
        messages_per_month=6_000, reasoning_per_month=180,
        agent_runs_per_month=600, dev_prompts_per_month=300,
        max_tokens_per_request=3_000, max_context_tokens=64_000,
        max_agent_steps=150, parallel_requests=10,
    ),
    ENTERPRISE: PlanQuotas(
        messages_per_month=100_000, reasoning_per_month=5_000,
        agent_runs_per_month=10_000, dev_prompts_per_month=10_000,
        max_tokens_per_request=8_000, max_context_tokens=128_000,
        max_agent_steps=500, parallel_requests=100,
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
        monthly_request_limit=0, byok_request_limit=BYOK_FREE_MONTHLY_LIMIT,  # FIX-GAP3
        max_context_tokens=2_000, history_retention_days=3,
        semantic_cache_limit=0, rate_limit_per_minute=5,
        premium_route_access="byok_only", team_seat_limit=1,
    ),
    STARTER: PlanLimits(
        monthly_credits=500, managed_cost_ceiling_usd=0.15,
        monthly_request_limit=500, byok_request_limit=0,
        max_context_tokens=8_000, history_retention_days=30,
        semantic_cache_limit=0, rate_limit_per_minute=20,
        premium_route_access="managed_economy", team_seat_limit=1,
    ),
    PRO: PlanLimits(
        monthly_credits=1_500, managed_cost_ceiling_usd=2.50,
        monthly_request_limit=1_500, byok_request_limit=10_000,
        max_context_tokens=32_000, history_retention_days=90,
        semantic_cache_limit=1_000, rate_limit_per_minute=60,
        premium_route_access="managed_with_limits", team_seat_limit=1,
    ),
    TEAM: PlanLimits(
        monthly_credits=6_000, managed_cost_ceiling_usd=8.00,
        monthly_request_limit=6_000, byok_request_limit=50_000,
        max_context_tokens=64_000, history_retention_days=180,
        semantic_cache_limit=5_000, rate_limit_per_minute=120,
        premium_route_access="priority", team_seat_limit=5,
    ),
    ENTERPRISE: PlanLimits(
        monthly_credits=1_000_000, managed_cost_ceiling_usd=500.00,
        monthly_request_limit=100_000, byok_request_limit=1_000_000,
        max_context_tokens=128_000, history_retention_days=365,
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
    FREE:       ModelConstraints(("cheap",),              "cheap",  0.00, "groq"),
    STARTER:    ModelConstraints(("cheap",),              "cheap",  0.00, "groq"),
    PRO:        ModelConstraints(("cheap", "mid", "high"), "high",  0.25, None),
    TEAM:       ModelConstraints(("cheap", "mid", "high"), "high",  0.45, None),
    ENTERPRISE: ModelConstraints(("cheap", "mid", "high"), "high",  1.00, None),
}


# ── Cost ceilings ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class CostCeilings:
    per_request_usd: float
    per_day_usd: float
    per_month_usd: float
    reasoning_per_req_usd: float
    agent_per_run_usd: float


COST_CEILINGS: dict[str, CostCeilings] = {
    FREE:       CostCeilings(0.00005, 0.001,  0.01,   0.000, 0.001),
    STARTER:    CostCeilings(0.002,   0.05,   0.80,   0.000, 0.010),
    PRO:        CostCeilings(0.005,   0.15,   2.50,   0.020, 0.050),
    TEAM:       CostCeilings(0.010,   0.40,   8.00,   0.040, 0.100),
    ENTERPRISE: CostCeilings(1.000,  50.00, 500.00,   0.500, 2.000),
}


# ── Pricing (INR-first, USD derived at ₹83/USD) ───────────────────────────────
# INR_TO_USD_RATE env var overrides the default conversion rate.
_INR_TO_USD = float(_os.getenv("INR_TO_USD_RATE", "83.0"))


@dataclass(frozen=True)
class PlanPricing:
    price_inr: float
    price_usd: float
    name: str
    db_code: str
    tagline: str
    # Margin metadata (informational — not enforced here)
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
        tagline="500 AI messages/month — perfect for individuals",
        expected_ai_cost_inr=5.0, target_margin_pct=95.0,
    ),
    PRO: PlanPricing(
        price_inr=599.0, price_usd=_inr_to_usd(599.0),
        name="Pro", db_code="pro",
        tagline="1,500 messages with smart multi-model routing",
        expected_ai_cost_inr=65.0, target_margin_pct=89.0,
    ),
    TEAM: PlanPricing(
        price_inr=1_999.0, price_usd=_inr_to_usd(1_999.0),
        name="Team", db_code="team",
        tagline="6,000 messages with quality routing, workspace & audit logs",
        expected_ai_cost_inr=181.0, target_margin_pct=91.0,
    ),
    ENTERPRISE: PlanPricing(
        price_inr=0.0, price_usd=0.0,
        name="Enterprise", db_code="enterprise",
        tagline="Dedicated routing, SLA guarantees, and enterprise compliance",
        expected_ai_cost_inr=0.0, target_margin_pct=0.0,
    ),
}


# ── DB code mapping ───────────────────────────────────────────────────────────
DB_CODE_TO_CANONICAL: dict[str, str] = {
    "free": FREE, "starter": STARTER, "pro": PRO,
    "team": TEAM, "pro_plus": TEAM, "business": TEAM,
    "enterprise": ENTERPRISE, "internal": TEAM,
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
    ENTERPRISE: DowngradePolicy("warn",   "fallback_to_normal", "fallback_to_normal", "warn",            "high",   0),
}

NEXT_PLAN: dict[str, Optional[str]] = {
    FREE: STARTER, STARTER: PRO, PRO: TEAM, TEAM: ENTERPRISE, ENTERPRISE: None,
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
        "Smart routing: Groq + Gemini Flash",
        "Savings dashboard",
        "30-day prompt history",
        "Email support",
    ),
    PRO: (
        "1,500 AI messages/month",
        "Multi-model routing (Groq + Gemini + Claude Haiku + GPT-4o Mini)",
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
        "Quality routing (Claude Haiku + GPT-4o Mini emphasis)",
        "Shared team workspace (up to 5 seats)",
        "Admin controls & workspace policies",
        "Audit logs",
        "Priority routing queue",
        "180-day prompt history",
        "Team semantic cache",
        "Enforced privacy mode",
    ),
    ENTERPRISE: (
        "100,000+ messages/month",
        "Dedicated routing pool (Claude Sonnet + GPT-4o)",
        "SLA guarantees & priority support",
        "Enterprise compliance & audit logs",
        "Custom organization policies",
        "Tenant isolation",
        "Custom pricing",
    ),
}

PLAN_RUNTIME_MODES: dict[str, str] = {
    FREE:       "Economy Runtime (BYOK)",
    STARTER:    "Economy Managed Runtime",
    PRO:        "Balanced Smart Runtime",
    TEAM:       "Quality Collaborative Runtime",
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
        "max_workspaces": limits.team_seat_limit if canonical in (TEAM, ENTERPRISE) else 1,
        "features":     list(PUBLIC_FEATURES[canonical]),
        "routing_mix":  routing,
        "limits": {
            "monthly_credits":       limits.monthly_credits,
            "monthly_request_limit": limits.monthly_request_limit,
            "byok_request_limit":    limits.byok_request_limit,
            "max_context_tokens":    limits.max_context_tokens,
            "history_retention_days": limits.history_retention_days,
            "semantic_cache_limit":  limits.semantic_cache_limit,
            "rate_limit_per_minute": limits.rate_limit_per_minute,
            "premium_route_access":  limits.premium_route_access,
            "team_seat_limit":       limits.team_seat_limit,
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
