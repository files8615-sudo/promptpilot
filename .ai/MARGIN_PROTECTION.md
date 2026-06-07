# Margin Protection Architecture

## Core Invariants
1. The platform MUST NOT operate at a negative gross margin for any single tenant over a 24-hour period.
2. High-tier models (GPT-4o, Claude 3.5 Sonnet) are mathematically barred for users whose LTV/CAC ratio is unprofitable, unless they are on BYOK.

## Detection Strategy
- `observability.py` emits `margin_alert` when `projected_margin_pct < 0`.
- Datadog triggers PagerDuty if fleet-wide margin drops below 35% for 10 minutes.

## Recovery Strategy
- Automated fallback to `cheap` tier models (e.g., Llama 3 8B via Groq) which operate at near-zero variable cost.