# Distributed Failure Scenarios & Propagation

## 1. Provider Brownouts (Elevated Latency/Errors)
- **Trigger**: Anthropic or OpenAI API experiences degraded performance (5xx errors, high TTFT).
- **Blast Radius**: Increased inference latency for assigned requests.
- **Detection**: `observability.py` detects P95 latency > `LATENCY_SLO_MS` and consecutive 502/504 errors.
- **Auto-recovery**: `FallbackChainBuilder` immediately routes next requests and retries current request to `Fallback Level 1` (e.g., Groq Llama 3).
- **Cost Impact**: Temporary drift in unit economics (fallback might be cheaper or more expensive).

## 2. Redis Stream Partition / Lag Explosion
- **Trigger**: Ledger workers die or network partition drops Redis stream consumption.
- **Blast Radius**: Billing ledger falls out of sync. `WalletGuard` evaluates stale daily spend.
- **Data Consistency Risks**: HIGH. Users might exceed daily budget `per_day_usd` because the sync hasn't updated Postgres.
- **Mitigation**: Alerting on Redis Consumer Group Lag > 10,000. Fallback: FastAPI pods can dynamically switch to synchronous DB billing writes if Redis ping fails, though this massively degrades inference latency.

## 3. WebSocket Fanout Overload
- **Trigger**: 100k+ concurrent active dashboard users triggering `EVT_ROI_UPDATED` simultaneously.
- **Blast Radius**: WebSocket pods OOM or saturate connection limits.
- **Containment**: WebSocket pods are strictly isolated from Inference pods. Inference remains unaffected.
- **Auto-recovery**: K8s evicts WS pods, clients implement exponential backoff reconnection.

## 4. Cache Stampede / Thundering Herd
- **Trigger**: Global hot prompt (e.g., a viral benchmark payload) requested 10k times a second before the first request writes to cache.
- **Blast Radius**: Massively duplicate calls to LLM provider.
- **Mitigation**: Request coalescing / Promise-based locking in the Edge layer.