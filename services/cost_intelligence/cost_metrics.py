"""
Cost Intelligence Prometheus Metrics
All metrics are production-grade, replay-safe, labeled per org/provider/model.
"""
from prometheus_client import Counter, Histogram, Gauge, Summary

# ── Request-level cost/profit ─────────────────────────────────────────────────
REQUEST_COST_USD = Histogram(
    "ai_request_cost_usd",
    "Provider cost per request in USD",
    ["org_id", "provider", "model", "tier"],
    buckets=[0.00001, 0.0001, 0.001, 0.01, 0.05, 0.1, 0.5, 1.0, 5.0],
)

REQUEST_REVENUE_USD = Histogram(
    "ai_request_revenue_usd",
    "Revenue per request in USD",
    ["org_id", "provider", "model", "tier"],
    buckets=[0.0001, 0.001, 0.01, 0.05, 0.1, 0.5, 1.0, 5.0, 20.0],
)

REQUEST_PROFIT_USD = Histogram(
    "ai_request_profit_usd",
    "Profit margin per request in USD",
    ["org_id", "provider", "model", "tier"],
    buckets=[-1.0, -0.1, 0.0, 0.001, 0.01, 0.1, 0.5, 1.0, 5.0],
)

REQUEST_MARGIN_PCT = Histogram(
    "ai_request_margin_pct",
    "Gross margin percentage per request",
    ["org_id", "provider", "model"],
    buckets=[0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100],
)

# ── Token efficiency ──────────────────────────────────────────────────────────
TOKENS_INPUT = Counter(
    "ai_tokens_input_total",
    "Total input tokens consumed",
    ["org_id", "provider", "model"],
)

TOKENS_OUTPUT = Counter(
    "ai_tokens_output_total",
    "Total output tokens generated",
    ["org_id", "provider", "model"],
)

TOKEN_EFFICIENCY_RATIO = Histogram(
    "ai_token_efficiency_ratio",
    "Output tokens / input tokens ratio",
    ["org_id", "provider", "model"],
    buckets=[0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 50.0],
)

COST_PER_TOKEN_USD = Gauge(
    "ai_cost_per_token_usd",
    "Effective cost per token by provider and model",
    ["provider", "model", "token_type"],
)

# ── Cache analytics ───────────────────────────────────────────────────────────
CACHE_HIT_SAVINGS_USD = Counter(
    "ai_cache_hit_savings_usd_total",
    "Total USD saved from cache hits",
    ["org_id", "cache_tier"],
)

CACHE_HIT_RATE = Gauge(
    "ai_cache_hit_rate",
    "Cache hit rate (0-1) sliding window",
    ["org_id", "cache_tier"],
)

CACHE_REQUESTS_TOTAL = Counter(
    "ai_cache_requests_total",
    "Total cache lookups",
    ["org_id", "cache_tier", "result"],
)

# ── Provider margin analysis ──────────────────────────────────────────────────
PROVIDER_MARGIN_PCT = Gauge(
    "ai_provider_margin_pct",
    "Current gross margin percentage per provider",
    ["provider", "model"],
)

PROVIDER_COST_USD_TOTAL = Counter(
    "ai_provider_cost_usd_total",
    "Total provider spend in USD",
    ["provider", "model", "region"],
)

PROVIDER_REVENUE_USD_TOTAL = Counter(
    "ai_provider_revenue_usd_total",
    "Total revenue attributed to provider",
    ["provider", "model"],
)

# ── Org/User profitability ────────────────────────────────────────────────────
ORG_PROFITABILITY_USD = Gauge(
    "ai_org_profitability_usd",
    "Net profit per org (rolling 24h)",
    ["org_id", "plan"],
)

ORG_BURN_RATE_USD_PER_HOUR = Gauge(
    "ai_org_burn_rate_usd_per_hour",
    "Org provider cost burn rate USD/hour",
    ["org_id"],
)

ORG_PROJECTED_MONTHLY_SPEND = Gauge(
    "ai_org_projected_monthly_spend_usd",
    "Projected monthly provider spend for org",
    ["org_id"],
)

USER_COST_USD = Counter(
    "ai_user_cost_usd_total",
    "Total provider cost attributed to user",
    ["org_id", "user_id"],
)

USER_REVENUE_USD = Counter(
    "ai_user_revenue_usd_total",
    "Total billed revenue from user",
    ["org_id", "user_id"],
)

# ── Routing analytics ─────────────────────────────────────────────────────────
ROUTING_DOWNGRADE_TOTAL = Counter(
    "ai_routing_downgrade_total",
    "Count of routing downgrades (premium → budget)",
    ["org_id", "from_model", "to_model", "reason"],
)

ROUTING_UPGRADE_TOTAL = Counter(
    "ai_routing_upgrade_total",
    "Count of routing upgrades",
    ["org_id", "from_model", "to_model", "reason"],
)

# ── Burn rate / anomaly ───────────────────────────────────────────────────────
GLOBAL_BURN_RATE_USD_PER_MIN = Gauge(
    "ai_global_burn_rate_usd_per_min",
    "Platform-wide provider cost burn rate per minute",
)

ANOMALY_DETECTED = Counter(
    "ai_cost_anomaly_detected_total",
    "Cost anomaly detections",
    ["org_id", "anomaly_type", "severity"],
)

COST_SPIKE_RATIO = Gauge(
    "ai_cost_spike_ratio",
    "Current cost / baseline cost ratio (spike detection)",
    ["org_id"],
)

# ── Daily aggregates (updated by workers) ─────────────────────────────────────
DAILY_REVENUE_USD = Gauge(
    "ai_daily_revenue_usd",
    "Today's total revenue in USD",
    ["date"],
)

DAILY_COST_USD = Gauge(
    "ai_daily_cost_usd",
    "Today's total provider cost in USD",
    ["date"],
)

DAILY_PROFIT_USD = Gauge(
    "ai_daily_profit_usd",
    "Today's gross profit in USD",
    ["date"],
)

DAILY_GROSS_MARGIN_PCT = Gauge(
    "ai_daily_gross_margin_pct",
    "Today's gross margin percentage",
    ["date"],
)
