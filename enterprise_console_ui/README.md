# Enterprise Console UI

This is the **Single Pane of Glass** for Prompt Intelligence administrators.
It replaces the fragmented VS Code extensions, standalone dashboards, and raw metrics exporters.

## Architecture

We use **Next.js 14 (App Router)** + **Tailwind CSS**.

### Unified Views:
1. **`/overview`**: Aggregates Spend Intelligence + Reliability Scorecards.
2. **`/traces`**: The unified Trace Explorer (from the interactive docs).
3. **`/policies`**: The Marketplace UI for pulling and deploying PolicyPacks.
4. **`/settings`**: SKU management and quota enforcement visibility.

All components must fetch data directly from the unified **Control Plane API** rather than talking to individual fragmented microservices.
