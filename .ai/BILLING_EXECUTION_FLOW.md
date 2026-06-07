# Billing & Ledger Execution Flow

## 1. Subscription State Machine
- `TRIAL`: 14 days, hard limits via `COST_CEILINGS.per_day_usd`.
- `ACTIVE_PRO`: Paid via Stripe. Soft limits, downgrade pathways active.
- `ACTIVE_PRO_PLUS`: Enterprise scale. Custom rate limits. BYOK enabled.
- `PAST_DUE`: Failed payment. Grace period of 3 days before degrading to `FREE` constraints.
- `CANCELED`: Immediate transition to `FREE` upon billing cycle end.

## 2. Quota Enforcement Flow
1. **Pre-Inference (`dependencies.py`)**: `WalletGuard` checks `Redis` for `tenant_id:daily_spend`.
2. **Evaluation**: If `daily_spend` > `CostCeilings.per_day_usd`, check `DowngradePolicy`.
3. **Action**: If policy is `block`, HTTP 429 returned. If `downgrade_model`, `req.force_tier` is mutated to `cheap`.
4. **Post-Inference**: Final `actual_cost_usd` published to `EVT_LEDGER_UPDATE`.

## 3. Cost Predictor Lifecycle
- Triggered dynamically inside `engine.decide`.
- Reads `TokenEstimator.estimate(raw_input)`.
- Multiplies by `ProviderPricing.per_1m_input`.
- Predicts output tokens using `HistoricalAverage(task_type)`.
- Fails safe: If provider pricing missing, falls back to `default_tier_pricing`.

## 4. Ledger Synchronization
- **Producer**: FastAPI request context upon completion.
- **Queue**: Redis Stream `billing_ledger_events`.
- **Consumer**: `workers/ledger_sync.py` consumes in batches of 100.
- **Persistence**: Writes atomic Upserts to Postgres `tenant_billing_ledger`.
- **Idempotency**: Managed via `request_id` unique constraint.

## 5. Margin Protection Systems
- Enforced at routing layer (Rule 11).
- `compute_margin(cost_usd, monthly_revenue, monthly_spend)`
- If projected margin drops below `MARGIN_FLOOR_PCT` (e.g., 40%), forces downgrade from `high` tier to `mid` tier to preserve unit economics.