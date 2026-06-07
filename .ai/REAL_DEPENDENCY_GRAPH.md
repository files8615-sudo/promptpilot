# Core System Dependency & Execution Graphs

## 1. Routing Subsystem (`services/routing/`)
### Import Graph
`engine.py` -> `provider_registry.py`, `dynamic_weighter.py`, `cost_predictor.py`, `fallback_orchestrator.py`
`cost_predictor.py` -> `services/plan_config.py`, `database/models.py`
`fallback_orchestrator.py` -> `providers/*_adapter.py`

### Execution Order & Call Graph
1. `FastAPI.api_route` -> `engine.decide(RoutingRequest)`
2. `engine.decide` checks `CacheRouter` -> Returns L1 Hit OR proceeds.
3. `engine.decide` -> `ComplexityClassifier.classify()`
4. `engine.decide` -> `ModelConstraints` check.
5. `engine.decide` -> `DynamicWeighter.select_provider(tier)`
6. `engine.decide` -> `CostPredictor.estimate(provider, model)`
7. `engine.decide` -> `CostPredictor.compute_margin()`
8. `engine.decide` -> `FallbackChainBuilder.build(tier)`
9. Returns `RoutingDecisionV2` -> Emits telemetry -> Executes `fallback_orchestrator.execute()`.

### Middleware Chain
`Request` -> `RateLimitMiddleware` -> `JWTAuthMiddleware` -> `TenantQuotaMiddleware` -> `PIIScrubberMiddleware` -> `RoutingEngine`

### Async Boundaries
- Synchronous: Decision logic (`engine.decide`), Config parsing, Cache matching (if local).
- Asynchronous: External LLM Provider calls, Redis Stream publishing, DB Ledger writes.

### Failure Propagation Paths
- **DB Ledger Failure**: Queues locally in memory, async flushes via `sync_worker`. Does NOT block inference.
- **Provider API Timeout**: Caught by `fallback_orchestrator`, triggers `execute_next_in_chain()`. Blast radius contained.
- **Redis Cache Failure**: Bypasses semantic cache (degrades to L0 direct generation). Blast radius: Increased inference latency and COGS.