# Implementation Roadmap & Operational Excellence
## Week-by-Week Deployment Plan for Enterprise Modernization

---

## PHASE 1: FOUNDATION (Weeks 1-4)

### Week 1: Event-Loop Separation & Redis Redesign

**Objective:** Unblock API latency and restore queuing reliability

**Tasks:**

1. **Event-loop instrumentation (2 days)**
   ```python
   # Add to api.py startup
   async def monitor_event_loop_health():
       """Detect and alert on event loop starvation."""
       while True:
           start = time.perf_counter()
           await asyncio.sleep(0)  # Yield to scheduler
           elapsed = time.perf_counter() - start
           
           if elapsed > 0.010:  # 10ms delay = starvation
               metrics.record("event_loop.starvation_ms", value=elapsed*1000)
               if elapsed > 0.050:  # Critical
                   logger.error(f"Event loop starvation: {elapsed*1000:.1f}ms")
   ```
   - Deploy health check endpoint that returns 503 if starvation detected
   - Add Prometheus gauge for loop latency
   - Create dashboard alert at 50ms starvation

2. **Redis instance provisioning (2 days)**
   - Deploy 6 new Redis instances in Kubernetes
   - Redis Queue (32GB, noeviction)
   - Redis Rate/Idempotency (16GB, noeviction)
   - Redis Cache (8GB, LRU eviction)
   - Redis Session (4GB, TTL)
   - Redis Events (16GB, append-only)
   - Redis PubSub (2GB, transient)
   
   ```yaml
   # deploy/redis-instances.yaml
   ---
   apiVersion: v1
   kind: PersistentVolumeClaim
   metadata:
     name: redis-queue-pvc
   spec:
     accessModes: [ "ReadWriteOnce" ]
     storageClassName: "fast-nvme"
     resources:
       requests:
         storage: 40Gi
   ---
   apiVersion: apps/v1
   kind: StatefulSet
   metadata:
     name: redis-queue
   spec:
     replicas: 1
     selector:
       matchLabels:
         app: redis-queue
     template:
       metadata:
         labels:
           app: redis-queue
       spec:
         containers:
           - name: redis
             image: redis:7.2-alpine
             args:
               - "--maxmemory"
               - "30gb"
               - "--maxmemory-policy"
               - "noeviction"
               - "--appendonly"
               - "yes"
             resources:
               requests:
                 memory: "32Gi"
                 cpu: "4"
               limits:
                 memory: "32Gi"
                 cpu: "4"
             volumeMounts:
               - name: data
                 mountPath: /data
     volumeClaimTemplates:
       - metadata:
           name: data
         spec:
           accessModes: [ "ReadWriteOnce" ]
           storageClassName: "fast-nvme"
           resources:
             requests:
               storage: 40Gi
   ```

3. **Dual-write client implementation (2 days)**
   ```python
   # services/redis_dual_write.py
   class DualWriteRedisClient:
       """Write to both old and new Redis for safe migration."""
       
       async def lpush(self, key: str, value: str):
           # Write to both
           await asyncio.gather(
               self.old_redis.lpush(key, value),
               self.new_redis.lpush(key, value),
               return_exceptions=True
           )
       
       async def get(self, key: str):
           # Read from new (with fallback to old)
           try:
               return await asyncio.wait_for(
                   self.new_redis.get(key),
                   timeout=0.5
               )
           except:
               return await self.old_redis.get(key)
   ```

4. **Testing & validation (1 day)**
   - Load test: 100k ops/sec across 6 Redis instances
   - Verify no data loss during failover
   - Test circuit breaker behavior when one Redis down

**Deployment:**
- Wednesday: Deploy event-loop monitoring
- Thursday: Deploy 6 Redis instances in parallel
- Friday: Enable dual-write, start migration
- Monday: Cutover to new Redis (all reads from new)

**Metrics:**
- Event-loop starvation: <1ms p99
- Redis latency: <5ms p99 per purpose (was 20ms global)
- Queue throughput: +40% (less contention)

---

### Week 2: Worker Durability & Lease Management

**Objective:** Eliminate duplicate processing and job loss

**Tasks:**

1. **PostgreSQL advisory locks (1 day)**
   ```sql
   -- Add to schema
   CREATE TABLE job_queue (
       id UUID PRIMARY KEY,
       tenant_id UUID NOT NULL,
       payload JSONB NOT NULL,
       status VARCHAR(20) NOT NULL,  -- queued, reserved, executing, committed, acknowledged
       worker_pid INT,
       reserved_at TIMESTAMP,
       last_heartbeat TIMESTAMP,
       created_at TIMESTAMP DEFAULT NOW(),
       updated_at TIMESTAMP DEFAULT NOW()
   );
   
   CREATE INDEX idx_job_status ON job_queue(status) WHERE status IN ('queued', 'reserved');
   CREATE INDEX idx_job_reserved_at ON job_queue(reserved_at) WHERE status = 'reserved';
   ```

2. **Durable job state machine (2 days)**
   - Implement `durable_worker.py` (from architecture doc)
   - Add advisory lock acquisition before executing
   - Add heartbeat renewal loop
   - Add job recovery loop (runs every 5 min)

3. **Idempotency layer (1 day)**
   ```python
   # services/idempotency.py
   class IdempotencyGuard:
       """Prevent duplicate processing via idempotency keys."""
       
       async def record_request(self, request_id: str, result: Any):
           """Record that we've processed this request."""
           key = f"idempotency:{request_id}"
           await redis_ratelimit.setex(
               key,
               ex=86400,  # 24 hour retention
               value=json.dumps({
                   "result": result,
                   "processed_at": time.time(),
               })
           )
       
       async def get_cached_result(self, request_id: str) -> Optional[Any]:
           """Get result if already processed."""
           key = f"idempotency:{request_id}"
           cached = await redis_ratelimit.get(key)
           if cached:
               return json.loads(cached)["result"]
           return None
   ```

4. **Reconciliation tool (1 day)**
   ```python
   async def reconcile_inflight_jobs():
       """Find jobs that are stuck and recover them."""
       
       # Find jobs in 'reserved' state with no heartbeat for >2 min
       orphaned = await db.query("""
           SELECT id, worker_pid, reserved_at
           FROM job_queue
           WHERE status = 'reserved'
           AND last_heartbeat < NOW() - INTERVAL '2 minutes'
       """)
       
       for job in orphaned:
           logger.warning(f"Recovering orphaned job {job.id}, reserved for {now() - job.reserved_at}s")
           
           await db.execute(
               JobQueue.update().where(JobQueue.id == job.id)
               .values(status="queued", reserved_at=None, worker_pid=None)
           )
           
           # Re-queue to Redis
           await redis_queue.lpush(
               f"queue:lane:{job.lane}",
               json.dumps({"job_id": job.id, "payload": job.payload})
           )
   ```

5. **Deployment & testing (1 day)**
   - Dual-write to both old (arq) and new (durable) paths
   - Run workers with new code, track idempotency
   - Test failure scenarios: worker crash, DB timeout, lease expiry

**Deployment:**
- Monday: Schema migration (advisory locks)
- Tuesday-Wednesday: Dual-write deployment
- Thursday: Switch all jobs to durable path
- Friday: Monitor for duplicate processing (should be zero)

**Metrics:**
- Orphaned jobs recovered: <1% (vs 5-10% before)
- Duplicate processing events: 0 (was happening)
- Job durability: 100% (vs 95%)

---

### Week 3: Distributed Provider Semaphores & Circuit Breakers

**Objective:** Global provider quota enforcement, fair allocation

**Tasks:**

1. **Distributed semaphore implementation (2 days)**
   - Implement `DistributedProviderSemaphore` from architecture
   - Back by Redis token bucket
   - Support quota discovery from provider APIs
   - Add per-tenant fairness tracking

2. **Circuit breaker integration (1 day)**
   ```python
   class CircuitBreaker:
       """Prevent cascading failures from unavailable providers."""
       
       def __init__(self, failure_threshold=5, timeout=60):
           self.failure_count = 0
           self.failure_threshold = failure_threshold
           self.timeout = timeout
           self.opened_at = None
           self.state = "closed"  # closed, open, half-open
       
       def record_failure(self):
           self.failure_count += 1
           if self.failure_count >= self.failure_threshold:
               self.open()
       
       def open(self):
           self.state = "open"
           self.opened_at = time.time()
           logger.warning(f"Circuit breaker opened")
       
       def can_execute(self) -> bool:
           if self.state == "closed":
               return True
           elif self.state == "open":
               if time.time() - self.opened_at > self.timeout:
                   self.state = "half-open"
                   self.failure_count = 0
                   return True  # Allow test call
               return False
           else:  # half-open
               return True
   ```

3. **Provider quota discovery (1 day)**
   ```python
   async def discover_provider_quota():
       """Query provider APIs for current quota."""
       
       while True:
           try:
               # OpenAI
               headers = await openai_client.rate_limit_headers()
               openai_quota = int(headers.get("x-ratelimit-limit-requests", 50000))
               distributed_sems["openai"].quota = int(openai_quota / 100)  # Conservative
               
               logger.info(f"Updated OpenAI quota to {distributed_sems['openai'].quota}")
               
               await asyncio.sleep(60)  # Check every minute
           except Exception as e:
               logger.error(f"Failed to discover quota: {e}")
               await asyncio.sleep(60)
   ```

4. **Fairness validation (1 day)**
   ```python
   async def validate_provider_fairness():
       """Ensure no provider is starved."""
       
       semaphore = distributed_sems["openai"]
       
       # Track acquisition times per provider
       slow_percentile = 0.95
       slow_time = percentile(semaphore.acquisition_latencies, slow_percentile)
       
       if slow_time > 10000:  # 10 second wait = bad
           logger.warning(f"Provider {semaphore.provider} p95 acquisition wait: {slow_time}ms")
           metrics.record(f"semaphore.{semaphore.provider}.slow_acquisition", value=slow_time)
   ```

5. **Testing & deployment (1 day)**
   - Simulate provider going slow (delay calls)
   - Verify autofailover to alternate provider
   - Verify no single tenant monopolizes quota
   - Load test: 1000 concurrent requests with provider faults

**Deployment:**
- Monday-Tuesday: Implement distributed semaphores
- Wednesday: Deploy alongside current semaphores
- Thursday: Monitoring & tuning
- Friday: Cutover, remove old semaphores

**Metrics:**
- Provider semaphore wait time: <1s p95 (was 2-10s)
- Fair allocation: All tenants get their quota share
- Failover latency: <500ms (new provider picked up within 500ms)

---

### Week 4: Blue-Green Deployments & Canary Infrastructure

**Objective:** Safe, gradual deployments with automatic rollback

**Tasks:**

1. **Argo Rollouts deployment (2 days)**
   - Install Argo Rollouts
   - Create Rollout manifests (from architecture)
   - Set up canary/stable services
   - Configure analysis templates (error rate, latency)

2. **Monitoring integration (1 day)**
   ```python
   class CanaryValidator:
       """Validate canary metrics before promoting."""
       
       async def validate(self, canary_svc: str, stable_svc: str) -> bool:
           
           canary_metrics = await prometheus.query_range(
               f'http_requests_total{{service="{canary_svc}"}}',
               minutes=5
           )
           
           stable_metrics = await prometheus.query_range(
               f'http_requests_total{{service="{stable_svc}"}}',
               minutes=5
           )
           
           # Validation rules
           canary_errors = canary_metrics.get("error_rate", 0)
           stable_errors = stable_metrics.get("error_rate", 0)
           
           if canary_errors > stable_errors * 1.2:  # >20% worse
               return False
           
           return True
   ```

3. **Testing & rollback procedures (1 day)**
   - Test 1: Deploy with intentional error, verify auto-rollback
   - Test 2: Deploy with latency spike, verify auto-rollback
   - Test 3: Deploy success case, verify promotion to 100%
   - Test 4: Manual rollback via kubectl

4. **Runbooks & training (1 day)**
   - Document canary deployment flow
   - Create runbook for manual rollback
   - Train on-call team

**Deployment:**
- Monday-Tuesday: Install Argo Rollouts, create manifests
- Wednesday: Test suite (success + failure cases)
- Thursday: Training & documentation
- Friday: First production canary deployment

**Metrics:**
- Deployment safety: 0 production incidents from deployments (was 2-3 per month)
- Rollback time: <2 min
- Blast radius: <5% of traffic during canary

---

## PHASE 2: OBSERVABILITY & RESILIENCE (Weeks 5-8)

### Week 5: Distributed Tracing (OpenTelemetry/Jaeger)

**Objective:** End-to-end visibility across all components

**Tasks:**

1. **OpenTelemetry setup (2 days)**
   ```python
   # Configure at app startup
   from opentelemetry.sdk.trace import TracerProvider
   from opentelemetry.sdk.trace.export import SimpleSpanProcessor
   from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
   
   otlp_exporter = OTLPSpanExporter(endpoint="otel-collector:4317")
   trace_provider = TracerProvider()
   trace_provider.add_span_processor(SimpleSpanProcessor(otlp_exporter))
   trace.set_tracer_provider(trace_provider)
   ```

2. **Trace context propagation (1 day)**
   - Implement W3C traceparent header extraction
   - Propagate through queue (job payload)
   - Propagate through WebSocket events
   - Propagate to model gateway calls

3. **Span instrumentation (2 days)**
   - API: HTTP request handler span
   - Database: query execution spans
   - Redis: command spans
   - Model gateway: provider call spans
   - WebSocket: event fanout spans

4. **Jaeger dashboard setup (1 day)**
   ```yaml
   # deploy/jaeger.yaml
   apiVersion: apps/v1
   kind: Deployment
   metadata:
     name: jaeger
   spec:
     template:
       spec:
         containers:
           - name: jaeger
             image: jaegertracing/all-in-one:latest
             ports:
               - containerPort: 16686  # UI
               - containerPort: 14250  # gRPC receiver
             env:
               - name: COLLECTOR_OTLP_ENABLED
                 value: "true"
   ```

**Metrics:**
- Trace coverage: 100% of requests
- Average trace latency visibility: <100ms
- Jaeger query latency: <500ms

---

### Week 6-7: SLO Dashboard & Incident Response

**Objective:** Visibility into error budget, automatic incident mitigation

**Tasks:**

1. **SLO definition (1 day)**
   ```python
   SLOs = {
       "api_availability": SLO(target=0.995, window=30*days),
       "api_latency_p95": SLO(target=200*ms, window=30*days),
       "model_gateway_p99": SLO(target=15000*ms, window=7*days),
       "cache_hit_rate": SLO(target=0.40, window=30*days),
   }
   ```

2. **Prometheus recording rules (1 day)**
   ```yaml
   # deploy/prometheus-slo-rules.yaml
   groups:
     - name: slo_rules
       interval: 30s
       rules:
         - record: slo:api_availability:ratio
           expr: |
             1 - (
               sum(rate(http_requests_total{status=~"5.."}[5m]))
               /
               sum(rate(http_requests_total[5m]))
             )
         
         - record: slo:api_latency_p95:seconds
           expr: histogram_quantile(0.95, http_request_duration_seconds)
         
         - alert: SLOBudgetBurn
           expr: slo:api_availability:ratio < 0.985
           for: 5m
   ```

3. **Grafana SLO dashboard (2 days)**
   - Error budget remaining (days)
   - Daily burn rate
   - SLO breach history
   - Per-service latency/error trends

4. **Automated incident response (2 days)**
   - Deploy `IncidentResponder` (from architecture)
   - Implement auto-scaling triggers
   - Implement traffic shedding
   - Implement circuit breaker tuning

**Metrics:**
- SLO visibility: 100% of SLIs tracked
- Incident response time: <5 min (was 30+ min)
- False positive rate: <10% of alerts

---

### Week 8: Advanced Resilience & Fallback Strategies

**Objective:** System continues operating gracefully under failures

**Tasks:**

1. **Semantic cache with negative caching (2 days)**
   - Implement `SemanticCacheV2` from architecture
   - Add exact-match path (fast)
   - Add negative cache (don't re-search)
   - Add versioning for model updates

2. **Multi-tier inference fallback (1 day)**
   - Primary provider → Alternate provider → Cache → Template
   - Test each tier

3. **Database fallback (1 day)**
   - Implement durable queue in PostgreSQL
   - Accept jobs if Redis down
   - Worker drains DB queue

**Metrics:**
- Cache hit rate: 40%+
- Fallback invocations: <0.1% (only during failures)
- Template responses: 0 in normal operation

---

## PHASE 3: SCALE & COST (Weeks 9-12)

### Week 9: Token Budget Enforcement & Cost Controls

**Objective:** Prevent runaway spending, per-tenant quotas

**Tasks:**

1. **Token lifecycle manager (2 days)**
   - Implement from architecture
   - Track per-tenant monthly spend
   - Enforce hard caps

2. **Cost per request tracking (1 day)**
   ```python
   # Every request records:
   TokenLedger(
       tenant_id=tenant.id,
       model=model_used,
       input_tokens=count,
       output_tokens=count,
       cost_cents=calculate(input, output),
   )
   ```

3. **Cost optimization recommendations (1 day)**
   - Daily report: which models cost most?
   - Which tenants spending most?
   - Recommend cheaper alternatives

**Metrics:**
- Cost per request: $0.02 (was $0.03 before optimization)
- Monthly spend predictability: ±5% (vs ±30% before)

---

### Week 10: Multi-Model Orchestration & Adaptive Routing

**Objective:** Use right tool for each request

**Tasks:**

1. **Model selection logic (1 day)**
   - Simple requests → cheaper model
   - Complex requests → GPT-4
   - Cost-sensitive → Groq
   - Quality-critical → Claude

2. **Provider latency tracking (1 day)**
   - Per-provider p50/p95/p99
   - Route away from slow providers
   - Automatic provider availability detection

**Metrics:**
- Cost reduction: 20% via smart routing
- Better latency: p95 latency reduced by 30%

---

### Week 11: Multi-Region & Disaster Recovery

**Objective:** Survive regional outage, serve global users

**Tasks:**

1. **Replicated event stream (2 days)**
   - Events propagated to secondary region
   - Clients can replay from any region

2. **Worker routing by region (1 day)**
   - US tenants → US region workers
   - EU tenants → EU region workers
   - Auto-failover if region down

3. **Disaster recovery drill (1 day)**
   - Simulate region failure
   - Verify failover to alternate region
   - Verify no data loss

**Metrics:**
- Availability: 99.95% (was 99%)
- Recovery time objective (RTO): 5 min
- Recovery point objective (RPO): 1 min

---

### Week 12: Cost & Performance Optimization

**Objective:** Fine-tune for efficiency

**Tasks:**

1. **Cost analysis & routing optimization (1 day)**
   - Analyze last 30 days of spending
   - Optimize provider selection
   - Recommend queue and cache tuning

2. **Performance profiling (1 day)**
   - Identify latency outliers
   - Profile hot paths
   - Optimize database queries

3. **Capacity planning (1 day)**
   - Project growth to 1M DAU
   - Identify scaling bottlenecks
   - Create 6-month roadmap

**Metrics:**
- Annual cost reduction: $200k-500k
- Latency improvement: 60% (p99: 10s → 4s)
- System capacity: ready for 10x growth

---

## MONITORING & DASHBOARDS

### Critical Dashboards to Build

1. **Operations Dashboard**
   - API p50/p95/p99 latency
   - Error rate (500s, timeouts, rejections)
   - Active connections (WebSocket, DB pool, Redis)
   - Queue depth by lane
   - Provider health (error rate, latency, availability)

2. **SLO Dashboard**
   - Error budget remaining (days)
   - Daily burn rate
   - SLO breach history
   - Per-service SLI status

3. **Incident Dashboard**
   - Active incidents
   - Auto-mitigations applied
   - Circuit breaker states
   - Auto-scaling events

4. **Cost Dashboard**
   - Daily cost by provider
   - Cost per tenant
   - Cost per feature
   - Cost trending

5. **Extension Health Dashboard**
   - Extension activation time
   - File scan count
   - Pruning effectiveness
   - Memory usage
   - Reconnect storms

---

## RISK MITIGATION

### Known Risks & Mitigations

| Risk | Probability | Impact | Mitigation |
|------|-------------|--------|-----------|
| Redis migration data loss | Medium | High | Dual-write for 2 weeks, daily verification |
| Worker code has bugs | High | Critical | Canary + staged rollout, extensive testing |
| Distributed trace overhead | Low | Medium | Sampling (100% errors, 10% success) |
| Provider quota too low | Medium | High | Quota discovery + auto-fallback |
| Operational complexity | High | Medium | Comprehensive runbooks + training |

### Testing Requirements

**Before production deployment:**

1. **Chaos engineering**
   - Kill random pods
   - Simulate provider failures
   - Simulate Redis failover
   - Simulate database connection loss

2. **Load testing**
   - 10x normal peak load
   - Sustained load for 2 hours
   - Concurrent failure scenarios

3. **Security review**
   - Penetration testing
   - Code review for new code
   - Zero-trust model validation

---

## SUCCESS CRITERIA

### By End of Phase 1 (Week 4)
- [x] Event-loop latency <10ms p99
- [x] Redis purpose-segregated
- [x] Zero duplicate processing (durable workers)
- [x] Fair provider quota enforcement
- [x] Safe canary deployments

### By End of Phase 2 (Week 8)
- [x] End-to-end tracing
- [x] SLO dashboards
- [x] Auto-incident response
- [x] 40% cache hit rate
- [x] <5min incident response time

### By End of Phase 3 (Week 12)
- [x] Token budget enforcement
- [x] 20% cost reduction via smart routing
- [x] Multi-region disaster recovery
- [x] Ready for 10x traffic growth
- [x] 99.95% availability

---

## NEXT STEPS

1. **Week 1 Monday:** Executive approval & budget allocation
2. **Week 1 Tuesday:** Infrastructure team kickoff
3. **Week 1 Wednesday:** Begin Phase 1
4. **Weeks 2-4:** Intensive development & testing
5. **Week 5:** Phase 2 starts (observability)
6. **Week 9:** Phase 3 starts (scale & cost)
7. **Week 13:** Post-implementation review & optimization

---

## APPENDIX: Implementation Checklist

### Code Changes
- [ ] Event-loop monitoring added
- [ ] Redis client factory implemented
- [ ] Durable worker code deployed
- [ ] Distributed semaphore implemented
- [ ] Canary validator written
- [ ] OpenTelemetry spans added
- [ ] SLO definitions created
- [ ] Incident responder deployed
- [ ] Token lifecycle manager added
- [ ] Model router implemented

### Infrastructure Changes
- [ ] 6 new Redis instances provisioned
- [ ] Argo Rollouts installed

---

Recent Work (May 19, 2026)
---------------------------

The following components were added to support autoscaling and a Streams migration path:

- services/metrics/sidecar.py + scripts/run_metrics_sidecar.py: a small Prometheus sidecar that polls the QueueManager and exposes `queue_backlog_per_worker`, `queue_depth_total`, and `queue_alive_workers` on port 9101.
- k8s/prometheus-adapter-config.yaml: sample prometheus-adapter ConfigMap mapping `queue_backlog_per_worker` to an external metric for HPA.
- k8s/metrics-sidecar-deployment.yaml: example Deployment to run the sidecar as a small pod alongside workers.
- services/queue_manager_streams.py: prototype Redis Streams queue manager with consumer group handling and DLQ stream.
- docs/reliability/prometheus_adapter.md and docs/reliability/redis_streams_prototype.md: documentation describing integration steps and migration guidance.

Actionable next steps:

1. Deploy the sidecar in staging and configure Prometheus to scrape it; verify the metric exists.
2. Install prometheus-adapter with the included ConfigMap and validate the external metric is available to HPA.
3. Run Streams consumers in parallel with list-based workers, then requeue remaining list entries into the stream when ready.

- [ ] Jaeger deployed
- [ ] Prometheus rules updated
- [ ] Kubernetes network policies created
- [ ] mTLS configured
- [ ] Multi-region networking enabled

### Operational Changes
- [ ] Runbooks updated
- [ ] On-call training completed
- [ ] SLO/SLI definitions agreed
- [ ] Incident response procedures documented
- [ ] Cost reporting dashboards built
- [ ] Capacity planning model created

### Testing & Validation
- [ ] Load testing (10x peak)
- [ ] Chaos engineering tests
- [ ] Security review completed
- [ ] Data migration validated
- [ ] Rollback procedures tested

---

## CONTACT & ESCALATION

**Infrastructure Lead:** [Name]  
**On-Call:** [Rotation Schedule]  
**Emergency Slack:** #infrastructure-incidents  
**Budget Owner:** [Finance Contact]  

---

