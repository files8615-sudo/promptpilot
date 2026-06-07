import os, sys
sys.path.insert(0, '.')
os.environ.setdefault("DATABASE_URL", "postgresql://dummy:dummy@localhost/dummy")
os.environ.setdefault("GROQ_API_KEY", "")
os.environ.setdefault("OPENAI_API_KEY", "")
os.environ.setdefault("SECRET_KEY", "dummy")

from config import MODEL_METRICS
from services.plan_config import (
    PLAN_PRICING, PLAN_QUOTAS, COST_CEILINGS, PLAN_LIMITS,
    MODEL_CONSTRAINTS, PLAN_ORDER
)

REAL_RATES = {
    "llama-3.1-8b-instant":       {"in": 0.05,  "out": 0.08},
    "llama-3.3-70b-versatile":    {"in": 0.59,  "out": 0.79},
    "gpt-4o":                     {"in": 2.50,  "out": 10.00},
    "gpt-4o-mini":                {"in": 0.15,  "out": 0.60},
    "gpt-4":                      {"in": 30.00, "out": 60.00},
    "gpt-3.5-turbo":              {"in": 0.50,  "out": 1.50},
    "claude-3-5-sonnet-20241022": {"in": 3.00,  "out": 15.00},
    "gemini-1.5-flash":           {"in": 0.075, "out": 0.30},
    "gemini-1.5-pro":             {"in": 3.50,  "out": 10.50},
}

TIER_MAP = {
    "llama-3.1-8b-instant":       "cheap",
    "llama-3.3-70b-versatile":    "mid",
    "gpt-4o-mini":                "mid",
    "gpt-3.5-turbo":              "mid",
    "gpt-4o":                     "high",
    "gpt-4":                      "high",
    "claude-3-5-sonnet-20241022": "high",
    "gemini-1.5-flash":           "mid",
    "gemini-1.5-pro":             "high",
}

SEP = "=" * 80

# ── 1. Providers & Models ─────────────────────────────────────────────────────
print(SEP)
print("  PROVIDERS & MODELS")
print(SEP)
print(f"  {'PROVIDER':<10} {'MODEL':<40} {'TIER':<6} {'IN $/1M':>10} {'OUT $/1M':>10} {'QUALITY':>8}")
print("-" * 80)
for model, m in MODEL_METRICS.items():
    r = REAL_RATES.get(model, {})
    in_r  = r.get("in",  m["cost"])
    out_r = r.get("out", m["cost"])
    tier  = TIER_MAP.get(model, "mid")
    prov  = m["provider"]
    qual  = m["quality"]
    print(f"  {prov:<10} {model:<40} {tier:<6} {in_r:>10.3f} {out_r:>10.3f} {qual:>8}")

# ── 2. Plans ──────────────────────────────────────────────────────────────────
print()
print(SEP)
print("  PLAN PRICES, QUOTAS & COST CEILINGS")
print(SEP)
for plan in PLAN_ORDER:
    p  = PLAN_PRICING[plan]
    q  = PLAN_QUOTAS[plan]
    c  = COST_CEILINGS[plan]
    mc = MODEL_CONSTRAINTS[plan]
    lm = PLAN_LIMITS[plan]
    print(f"""
  [{plan.upper()}]  {p.name}
    Revenue ........ INR {p.price_inr:>6.0f} / ${p.price_usd:>6.2f} /month
    Managed cap .... ${c.per_month_usd:>8.2f}/month  |  ${c.per_day_usd:.4f}/day  |  ${c.per_request_usd:.5f}/request
    Model tier ..... {mc.max_tier}  (high-tier hit-rate: {mc.high_tier_probability*100:.0f}%)
    Messages ....... {q.messages_per_month:>7,}/month  |  Reasoning: {q.reasoning_per_month}  |  Agent: {q.agent_runs_per_month}
    Token cap ...... {q.max_tokens_per_request:>5} /request  |  Context: {q.max_context_tokens:,}
    Rate limit ..... {lm.rate_limit_per_minute} req/min  |  Seats: {lm.team_seat_limit}""")

# ── 3. Margin Analysis ────────────────────────────────────────────────────────
def cost_per_req(model, in_tok, out_tok):
    r = REAL_RATES.get(model, {"in": MODEL_METRICS[model]["cost"], "out": MODEL_METRICS[model]["cost"]})
    return (in_tok / 1_000_000) * r["in"] + (out_tok / 1_000_000) * r["out"]

# Scenarios: (label, plan, model, avg_in_tokens, avg_out_tokens, description)
scenarios = [
    ("FREE / cheap", "free", "llama-3.1-8b-instant",       200, 500,
     "Free users force-routed to cheap Groq"),
    ("PRO / typical", "pro",  "llama-3.3-70b-versatile",    400, 1800,
     "80% of Pro requests (mid tier Groq)"),
    ("PRO / worst",   "pro",  "gpt-4o",                     400, 1800,
     "20% of Pro requests hit GPT-4o (high tier, capped)"),
    ("PRO / claude",  "pro",  "claude-3-5-sonnet-20241022", 400, 1800,
     "Pro user on architect mode (Claude, capped at per-req limit)"),
    ("PRO / gemini",  "pro",  "gemini-1.5-pro",             400, 1800,
     "Pro user on Gemini Pro (High tier, capped at per-req limit)"),
    ("TEAM / typical","team", "llama-3.3-70b-versatile",    600, 3000,
     "Team mid-tier Groq"),
    ("TEAM / worst",  "team", "claude-3-5-sonnet-20241022", 600, 3000,
     "Team worst-case: all Claude, 100% high-tier"),
    ("TEAM / GPT4o",  "team", "gpt-4o",                     600, 3000,
     "Team on GPT-4o (100% high tier)"),
    ("TEAM / gemini", "team", "gemini-1.5-pro",             600, 3000,
     "Team on Gemini Pro (100% high tier)"),
]

print()
print(SEP)
print("  MARGIN ANALYSIS")
print("  Formula: margin = (monthly_revenue - managed_cost_cap_hit) / monthly_revenue")
print("  Cost is capped at per_request_usd and per_month_usd (plan_config.COST_CEILINGS)")
print(SEP)
print(f"  {'SCENARIO':<20} {'MODEL':<28} {'$/req raw':>10} {'$/req cap':>10} {'cost/mo':>9} {'revenue':>9} {'MARGIN':>8}")
print("-" * 100)
for label, plan_key, model, in_tok, out_tok, desc in scenarios:
    q = PLAN_QUOTAS[plan_key]
    c = COST_CEILINGS[plan_key]
    p = PLAN_PRICING[plan_key]
    msgs = q.messages_per_month
    rpr       = cost_per_req(model, in_tok, out_tok)
    rpr_cap   = min(rpr, c.per_request_usd)
    monthly   = min(rpr_cap * msgs, c.per_month_usd)
    rev       = p.price_usd
    margin    = ((rev - monthly) / rev * 100) if rev > 0 else float("inf")
    flag = " [!]" if margin < 50 else (" [OK]" if margin >= 65 else "")
    print(f"  {label:<20} {model:<28} ${rpr:>9.6f} ${rpr_cap:>9.6f} ${monthly:>8.4f} ${rev:>8.2f} {margin:>7.1f}%{flag}")
    print(f"  {'':20}  {desc}")
    print()

print(SEP)
print("  BLENDED PRO MARGIN (80% mid + 20% high-tier weighted)")
print(SEP)
q = PLAN_QUOTAS["pro"]
c = COST_CEILINGS["pro"]
p = PLAN_PRICING["pro"]
msgs = q.messages_per_month
groq_rpr   = min(cost_per_req("llama-3.3-70b-versatile", 400, 1800), c.per_request_usd)
gpt4o_rpr  = min(cost_per_req("gpt-4o", 400, 1800), c.per_request_usd)
blended_rpr = 0.80 * groq_rpr + 0.20 * gpt4o_rpr
blended_mo  = min(blended_rpr * msgs, c.per_month_usd)
rev = p.price_usd
margin = (rev - blended_mo) / rev * 100
print(f"  Groq  (80%): ${groq_rpr:.6f}/req")
print(f"  GPT4o (20%): ${gpt4o_rpr:.6f}/req")
print(f"  Blended avg: ${blended_rpr:.6f}/req  x  {msgs:,} messages = ${blended_mo:.4f}/month")
print(f"  Revenue:     ${rev:.2f}/month")
print(f"  GROSS MARGIN: {margin:.1f}%  (before infra costs)")
print()
print("  Rule of thumb:")
print("    Pro:    65-74% gross margin (infra deduction ~$1.50-2/user => net ~50-60%)")
print("    Team:   68-78% gross margin (infra deduction ~$2/user => net ~60-70%)")
print("    Free:   No margin — BYOK design, managed cap $0.01 is safety net only")
