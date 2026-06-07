# Outage-Oriented Runbook

**Last Updated:** April 2026  
**Purpose:** Rapid incident response, failure point analysis, and system hardening roadmap

---

## Table of Contents
1. [Failure Injection Points by Lane](#failure-injection-points-by-lane)
2. [Redis Key Tracking & Lifetimes](#redis-key-tracking--lifetimes)
3. [Prioritized Hardening Patches](#prioritized-hardening-patches)

---

## Failure Injection Points by Lane

### Lane 1: Prompt Analysis (Primary Load-Bearing Lane)

#### Criticality: **CRITICAL** 🔴
- Handles 80%+ of system load
- CPU-intensive LLM calls
- Affects all user submissions

#### Failure Scenarios & Expected Behavior

| Scenario | Trigger | Expected Behavior | Recovery | Patch |
|----------|---------|-------------------|----------|-------|
| **Redis Outage** | Redis connection lost | In-flight dedup fails → duplicate submissions; AIMD L drops to 50 (floor) | Auto-reconnect (30s timeout); cache bypass; 3s per retry | [P1: Redis Connection Pool](#p1-redis-resilience) |
| **LLM Provider Down** | groq/openai API 503 | Circuit breaker trip (3 consec failures) → fallback chain; if all fail → 503 to client | Exponential backoff (1s, 2s, 4s, 8s); manual provider switch | [P2: LLM Provider Failover](#p2-llm-provider-hardening) |
| **Adaptive Overload** | `adaptive:L_overloaded` TTL expires (300s) | L state lost → immediate cap drop on next request; jitter in admission control | Decay function resets to L=50; 30s cleanup cycle | [P3: AIMD Decay State](#p3-aimd-state-persistence) |
| **In-Flight Dedup Collision** | Multiple requests with identical hash | First waiter wins; others blocked on channel; if channel expires (35s) → orphaned waiters retry | Pub/sub wakeup within 35s; retry logic kicks in after 35s timeout | [P4: Dedup Timeout Hardening](#p4-dedup-channel-cleanup) |
| **Cache Key Collision** | Hash collision on `hash(prompt+mode+payload)` | Stale analysis returned; user sees incorrect optimization | Deterministic—shouldn't occur with SHA-256; if suspected, bypass on second attempt | [P5: Cache Key Validation](#p5-cache-collision-detection) |
| **Queue Depth Metric Loss** | `q_fast_stream` / `q_heavy_analyze` keys expire | AIMD cannot measure congestion; admission control blind for 100ms windows | Fallback to wall-clock latency estimation; degraded SLA | [P6: Metrics Persistence](#p6-queue-depth-fallback) |
| **Active Jobs Zset Corruption** | `active_jobs_zset` has stale entries (no expiry) | Autoscaling uses inflated job count → over-provision; cost spike | Manual cleanup script; add lazy deletion to worker completion | [P7: Active Jobs Cleanup](#p7-active-jobs-garbage-collection) |

#### Lane Health Checks (Every 30s)

```bash
# Check in-flight dedup liveness
redis-cli EXISTS inflight:*

# Check AIMD state freshness
redis-cli TTL adaptive:L_overloaded
# Expected: 200–300s remaining; < 50s = refresh needed

# Check queue depth consistency
redis-cli LLEN q_fast_stream
redis-cli LLEN q_heavy_analyze

# Check active jobs (should decay naturally)
redis-cli ZCARD active_jobs_zset
# Warn if > 10,000 and > 2 hours since worker restart
```

#### Incident Response

**If Prompt Lane Degraded:**
1. Check Redis connectivity: `redis-cli ping`
2. Verify LLM provider health: `curl https://api.groq.com/health` (or openai equivalent)
3. Review AIMD state: `redis-cli GET adaptive:L_overloaded` (TTL should be > 50s)
4. Force dedup refresh: `redis-cli DEL inflight:* channel:result:*` (⚠️ may cause duplicate LLM calls)
5. Trigger metrics reset: `redis-cli DEL q_fast_stream q_heavy_analyze v2:metrics:*`

---

### Lane 2: Job Queue (Secondary Load-Bearing Lane)

#### Criticality: **HIGH** 🟠
- Batch processing backend
- Queues can backlog during API degradation
- Tied to worker autoscaling

#### Failure Scenarios & Expected Behavior

| Scenario | Trigger | Expected Behavior | Recovery | Patch |
|----------|---------|-------------------|----------|-------|
| **Queue Enqueue Failure** | Redis `LPUSH` timeout | Job rejected with 503; client retries; queue backlog grows | Worker resume → `RPOP` catch-up; manual drain if > 10k backlog | [P8: Queue Overflow Protection](#p8-queue-overflow-protection) |
| **Worker Downscale During Load** | HPA scales to 0 workers | Jobs accumulate in queue; admission control should throttle API | Wait for HPA cool-down (300s); manual scale-up via `kubectl scale` | [P9: HPA Minimum Replicas](#p9-hpa-floor-enforcement) |
| **Metrics Queue Lost** | `v2:metrics:queue_wait_ms` / `v2:metrics:worker_p95_ms` expire | Autoscaler blind; may under-provision → queue backlog | Fallback to wall-clock queue depth; manual scale recommendation | [P10: Metrics Persistence](#p10-metrics-ttl-hardening) |
| **Job Admission Quota Exceeded** | `active_jobs_zset` size > capacity | Admission check rejects with 429; user sees quota error | Wait 60s for job completion; manual worker scale-up | [P11: Admission Quota Elasticity](#p11-dynamic-quota-adjustment) |
| **Dead Letter Queue Missing** | Failed job not tracked | Job silently fails; customer unaware; no retry | Implement DLQ per lane; log all rejections to audit table | [P12: Dead Letter Queue](#p12-dead-letter-queue-implementation) |

#### Lane Health Checks (Every 60s)

```bash
# Queue depth
redis-cli LLEN q_fast_stream
redis-cli LLEN q_heavy_analyze

# Worker readiness (via `/metrics` endpoint)
curl http://worker:9090/metrics | grep worker_up

# Admission quota
redis-cli ZCARD active_jobs_zset
redis-cli GET v2:metrics:queue_wait_ms
```

---

### Lane 3: Billing (Revenue-Critical Lane)

#### Criticality: **CRITICAL** 🔴
- Webhook replay detection = revenue safety
- Stripe/Razorpay integrations
- Atomic SET NX operations

#### Failure Scenarios & Expected Behavior

| Scenario | Trigger | Expected Behavior | Recovery | Patch |
|----------|---------|-------------------|----------|-------|
| **Webhook Replay Collision** | Same `event_key` arrives twice within 600s | First webhook accepted; second rejected with 409 (Conflict) | Client retries with same event_key; safe replay prevention | Monitor 409 rates; spike = attacker or Stripe retry storm |
| **Redis Replay Key Loss** | `webhook:seen:{event_key}` expires early (< 600s) | Duplicate webhook accepted; double charge risk ⚠️ | Implement 2-phase check: Redis + DB audit; TTL hardening | [P13: Webhook Replay Hardening](#p13-webhook-replay-durability) |
| **Signature Verification Failure** | Invalid Razorpay/Stripe signature | Webhook rejected with 400 | Manual review in ops console; contact payment provider | Implement signature caching + rotation alerting |
| **Timestamp Tolerance Exceeded** | Event timestamp > 300s old | Rejected with 400 (prevents replay attacks) | Ensure client & server clocks sync; NTP monitoring | [P14: Clock Skew Detection](#p14-clock-skew-monitoring) |
| **Missing Webhook Secret** | Environment variable not set | 500 Internal Server Error on first webhook | Set STRIPE_SECRET_KEY / RAZORPAY_SECRET_KEY in secrets manager; restart | Pre-deployment secret validation |
| **Webhook Processing Timeout** | Database insert hangs | Redis key consumed but payment not recorded | Implement webhook timeout (10s max); move DB write to queue | [P15: Webhook Processing Async](#p15-webhook-async-handling) |

#### Lane Health Checks (Every 5m)

```bash
# Webhook key count (should be moderate; don't accumulate)
redis-cli SCAN 0 MATCH "webhook:seen:*" COUNT 1000 | wc -l
# Expected: < 10,000 keys

# Check TTL distribution
redis-cli SCAN 0 MATCH "webhook:seen:*" | xargs redis-cli TTL
# Expected: 100–600s

# Monitor 409 error rate
curl http://api:8080/metrics | grep "webhook.*409"
```

---

### Lane 4: Analytics (Non-Critical Lane)

#### Criticality: **LOW** 🟢
- Reporting only; doesn't affect submission flow
- Can degrade gracefully

#### Failure Scenarios & Expected Behavior

| Scenario | Trigger | Expected Behavior | Recovery | Patch |
|----------|---------|-------------------|----------|-------|
| **Analytics Cache Miss** | `ANALYTICS_CACHE_TTL_SECONDS` expires (15s) | DB query latency spike; possible 503 if DB slow | Cache hit again in 15s; fallback to read-only DB | Non-urgent |
| **Feature Flags Stale** | Flag cache expires | Old feature state used; feature rollout delayed by 15s | Refresh on next request; manual refresh endpoint available | Non-urgent |
| **LLM Provider Health Stale** | Health status cache old | Dashboard shows incorrect provider status | Refresh within 15s cache window; not user-facing | Non-urgent |

---

### Lane 5: Authentication (Gate Lane)

#### Criticality: **CRITICAL** 🔴
- Guards all upstream lanes
- JWKS cache staleness = security risk

#### Failure Scenarios & Expected Behavior

| Scenario | Trigger | Expected Behavior | Recovery | Patch |
|----------|---------|-------------------|----------|-------|
| **JWKS Cache Miss** | Supabase JWKS endpoint slow | Token validation delayed; possible 500 on first request | Retry with fallback cache; 3s timeout | [P16: JWKS Fallback](#p16-jwks-resilience) |
| **JWKS Rotation Not Detected** | New key not in cache for 3600s | Old tokens validated incorrectly; possible privilege escalation | Implement key rotation listener; lower TTL to 300s | [P17: JWKS Key Rotation](#p17-jwks-rotation-monitoring) |
| **Token Signature Invalid** | Client sends tampered token | Rejected with 401; no access | Client re-authenticates; check if attacker | Monitor 401 spike |
| **User Not Provisioned** | New user calls API before signup completes | 500 Internal Server Error (user not in DB) | Trigger provisioning workflow; retry after 5s | [P18: User Provisioning Race](#p18-async-user-provisioning) |

---

### Lane 6: AB Tests & User Management (Supporting Lanes)

#### Criticality: **LOW-MEDIUM** 🟢
- Non-blocking; doesn't gate submissions
- Isolated failures

#### Failure Scenarios & Expected Behavior

| Scenario | Trigger | Expected Behavior | Recovery | Patch |
|----------|---------|-------------------|----------|-------|
| **AB Test Experiment Locked** | Concurrent variant updates | Stale read; experiment state inconsistent | Implement row-level locking; conflict resolution | Non-urgent |
| **User History Sync Stuck** | Analytics aggregation hangs | User sees incomplete history | Timeout after 30s; show cached version | Non-urgent |

---

## Redis Key Tracking & Lifetimes

### Full Request Lifecycle: POST /analyze

#### Request Entry Point
**Endpoint:** `POST /api/v1/analyze`  
**Auth Check (Lane 5):** Token validation

```
Redis Operations During Auth:
├─ JWKS Cache Lookup
│  ├─ Key: `supabase:jwks`
│  ├─ TTL: 3600s (1 hour)
│  ├─ Size: ~4KB
│  └─ Expiry Action: Refresh from Supabase on next miss
│
└─ Token Validation
   ├─ Operation: Hash signature verification (CPU, not Redis)
   └─ Result: User context extracted
```

#### Lane 1 - Prompt Analysis Pipeline

```
Request Path: raw_prompt + mode (fast/pro/architect) + optimization_level

1️⃣  CACHE LOOKUP
    Key: cache_key = hash(raw_prompt + target_mode + payload)
    Type: STRING
    TTL: 86400s (24 hours)
    Size: 2–50KB (analysis JSON)
    Hit Probability: ~35% (high variance by use case)
    
    Action:
    ├─ HIT → Return cached analysis
    └─ MISS → Proceed to dedup check

2️⃣  IN-FLIGHT DEDUP CHECK
    Key: inflight:{cache_key}
    Type: STRING (marker: "processing")
    TTL: 35s (request timeout)
    Size: 1 byte
    
    Operation: SET NX EX 35
    └─ If already processing:
       ├─ Subscribe to channel: channel:result:{cache_key}
       ├─ BLPOP with timeout (35s)
       └─ Wait for other request to finish, then return result
    
    └─ If acquiring lock (SET succeeded):
       ├─ Proceed to LLM call
       └─ [LLM Processing: NOT Redis-backed]

3️⃣  LOAD TIER DETECTION (cache-within-cache)
    Key: q_fast_stream (list of job depths)
    Type: LIST
    TTL: None (maintained by worker heartbeat)
    Size: Num active jobs × 8 bytes
    
    Also Reads:
    ├─ q_heavy_analyze (same as above)
    ├─ active_jobs_zset (ZCARD for admission count)
    ├─ adaptive:L_overloaded (current load limit)
    └─ v2:metrics:queue_wait_ms (optional, for heuristics)
    
    Computation: ← THESE ARE NOT WRITTEN, ONLY READ FOR DECISION
    ├─ If queue_len > L → overloaded
    ├─ If queue_len normal → degraded or normal
    └─ Adjust L via AIMD

4️⃣  AIMD ADAPTIVE CONTROL
    Key: adaptive:L_overloaded
    Type: STRING (JSON: {"L": 750, "last_update": timestamp})
    TTL: 300s
    Size: ~30 bytes
    
    Operations (on congestion):
    ├─ GET adaptive:L_overloaded
    ├─ Compute new_L = current_L × 0.875 (multiplicative decrease)
    ├─ SET adaptive:L_overloaded <new_L> EX 300
    └─ If congestion clears → ADD 10 to L (additive increase)
    
    Bounds: [50, 1200]
    Tick: Every 60s across all replicas (via scheduler)

5️⃣  LLM CALL → NO REDIS OPERATIONS
    CPU-bound: LLM inference, token counting, cost calc

6️⃣  ANALYSIS RESULT STORAGE
    Key: cache_key (same as step 1)
    Type: STRING (JSON: full analysis)
    TTL: 86400s (24 hours)
    
    Operation: SET cache_key <analysis_json> EX 86400
    Size: 2–50KB (analysis with all modes)

7️⃣  DEDUP NOTIFICATION (if step 2 acquired lock)
    Key: channel:result:{cache_key}
    Type: Pub/Sub Channel
    
    Operation: PUBLISH channel:result:{cache_key} <analysis>
    Subscribers: All waiters from step 2
    
    Then: DELETE inflight:{cache_key} (cleanup)

🔄  CONCURRENT REQUEST HANDLING
    If 2nd request arrives during LLM processing:
    ├─ Step 1: Cache miss (analysis not yet written)
    ├─ Step 2: SET NX fails (inflight lock exists)
    ├─ Subscribe to channel:result:{cache_key}
    └─ Block (BLPOP) until first request publishes result (max 35s)

❌  FAILURE RECOVERY
    If LLM call fails:
    ├─ DELETE inflight:{cache_key} (release lock immediately)
    ├─ PUBLISH channel:result:{cache_key} <error>
    └─ Waiters wake and retry (client-side exponential backoff)
```

#### Lane 2 - Job Queue Pipeline

```
Request Path: POST /api/v2/jobs

1️⃣  ADMISSION CONTROL
    Checks:
    ├─ GET adaptive:L_overloaded (if > current queue depth → admit)
    ├─ ZCARD active_jobs_zset (if < quota → admit)
    └─ Queue depth: LLEN q_fast_stream OR q_heavy_analyze
    
    Decision: Admit or Reject (429 Overloaded)

2️⃣  ENQUEUE JOB
    Key: q_fast_stream OR q_heavy_analyze (based on tier)
    Type: LIST (job IDs)
    TTL: None (maintained by worker)
    Size: 1 ID per job (~36 bytes UUID)
    
    Operation: LPUSH q_fast_stream <job_id>
    Result: Job queued

3️⃣  ADD TO ACTIVE JOBS TRACKER
    Key: active_jobs_zset
    Type: SORTED SET (score = timestamp)
    TTL: None (garbage collected by worker completion)
    
    Operation: ZADD active_jobs_zset <now_timestamp> <job_id>
    
    Purpose: Track job lifetimes for autoscaling heuristics

4️⃣  RECORD METRICS
    Keys: 
    ├─ v2:metrics:queue_wait_ms (current avg wait in ms)
    ├─ v2:metrics:worker_p95_ms (p95 latency in ms)
    
    Type: STRING (numeric values)
    TTL: 120s (rolling window)
    
    Operation: SET v2:metrics:queue_wait_ms <value> EX 120
    
    Purpose: Autoscaler uses to compute target replicas via Little's Law

🔄  WORKER PROCESSING
    Worker reads via: RPOP q_fast_stream
    ├─ Process job (CPU-bound, not Redis)
    ├─ Mark complete: ZREM active_jobs_zset <job_id>
    └─ (Optional) Record result to DB
```

#### Lane 3 - Billing Webhook Pipeline

```
Request Path: POST /api/webhooks/stripe (or /razorpay)

1️⃣  SIGNATURE VERIFICATION
    Operation: Hash(payload, secret_key)
    Not Redis-backed; CPU only

2️⃣  WEBHOOK REPLAY DETECTION (CRITICAL)
    Key: webhook:seen:<event_key>
    Type: STRING (arbitrary value, e.g., "1")
    TTL: 600s (WEBHOOK_REPLAY_TTL_SECONDS)
    Size: 1 byte
    
    Operation: SET NX EX 600 webhook:seen:<event_key> "1"
    
    Behavior:
    ├─ First webhook: SET succeeds → Continue processing
    └─ Duplicate within 600s: SET fails → Return 409 Conflict
    
    Atomicity: SET NX EX is atomic; no race condition

3️⃣  DATABASE UPDATE (outside Redis)
    Insert webhook event + payment record to PostgreSQL
    
    ⚠️  RACE CONDITION RISK:
    If DB write fails AFTER Redis SET:
    ├─ Redis key consumed (600s TTL starts)
    ├─ Duplicate ignored for next 600s
    └─ Payment missing; manual reconciliation needed
    
    Mitigation: [P13] 2-phase commit or DLQ

🔄  RECOVERY
    If webhook processing hangs:
    ├─ TTL expires after 600s
    ├─ Duplicate webhook accepted
    └─ Manual audit & reconciliation needed

⏰  TTL EXPIRATION BEHAVIOR
    After 600s, Redis deletes webhook:seen:<event_key>
    ├─ If legitimate retry arrives → accepted
    └─ If attacker resends old webhook → accepted (but DB check catches duplicate)
```

#### Lane 4 - Analytics / Feature Flags

```
Request Path: GET /api/analytics/recent

1️⃣  CACHE LOOKUP
    Key: analytics:cache:recent:<user_id>
    Type: STRING (JSON array)
    TTL: 15s (ANALYTICS_CACHE_TTL_SECONDS)
    Size: 1–10KB
    
    Miss: Query DB; cache result

2️⃣  FEATURE FLAG LOOKUP
    Keys:
    ├─ feature:debugger
    ├─ feature:cost_analyzer
    ├─ feature:ab_test
    ├─ feature:multi_model
    
    Type: STRING (boolean)
    TTL: 15s
    Size: 1 byte each
    
    Miss: Default behavior; refresh on next request
```

#### Lane 5 - Authentication

```
Request: Any API call (checks token in Header)

1️⃣  JWKS CACHE LOOKUP
    Key: supabase:jwks
    Type: STRING (JSON public key set)
    TTL: 3600s (SUPABASE_JWKS_CACHE_TTL_SECONDS)
    Size: ~4KB
    
    Hit: Use cached JWKS
    Miss: Fetch from Supabase (network call)

2️⃣  TOKEN VALIDATION
    Operation: Verify JWT signature using cached JWKS
    Not Redis-backed; CPU only
```

---

### Redis Key Summary Table

| Lane | Key Pattern | Type | TTL | Size | Write Frequency | Critical? |
|------|-------------|------|-----|------|-----------------|-----------|
| Prompts | `cache_key` | STRING | 86400s | 2–50KB | Low (~35% hit) | ✅ Yes |
| Prompts | `inflight:{cache_key}` | STRING | 35s | 1B | High (per request) | ✅ Yes |
| Prompts | `channel:result:{cache_key}` | Pub/Sub | 35s | ∝ subscribers | High | ✅ Yes |
| Prompts | `q_fast_stream` | LIST | None | ∝ jobs | High | ✅ Yes |
| Prompts | `q_heavy_analyze` | LIST | None | ∝ jobs | High | ✅ Yes |
| Prompts | `active_jobs_zset` | ZSET | None | ∝ jobs | High | ✅ Yes |
| Prompts | `adaptive:L_overloaded` | STRING | 300s | 30B | Med (per tick) | ✅ Yes |
| Jobs | `v2:metrics:queue_wait_ms` | STRING | 120s | 4B | Med | ✅ Yes |
| Jobs | `v2:metrics:worker_p95_ms` | STRING | 120s | 4B | Med | ✅ Yes |
| Billing | `webhook:seen:{event_key}` | STRING | 600s | 1B | High | ✅ Yes |
| Auth | `supabase:jwks` | STRING | 3600s | 4KB | Low | ✅ Yes |
| Analytics | `analytics:cache:*` | STRING | 15s | 1–10KB | Med | ❌ No |
| Analytics | `feature:*` | STRING | 15s | 1B | Low | ❌ No |

---

## Prioritized Hardening Patches

### P1: Redis Resilience
**Risk:** Redis unavailability → complete system failure (cache bypass fails)  
**Impact:** Critical path degradation; all lanes affected  
**MTTR Current:** 2–5 minutes (manual intervention)

**Changes:**
1. Implement connection pooling with exponential backoff (1s, 2s, 4s, 8s, 16s)
2. Add cache bypass mode: if Redis timeout > 5s, skip cache reads
3. Queue all mutations during Redis downtime; flush on reconnect
4. Alert on Redis unavailability after 30s

**Implementation:**
```python
# redis_service.py
class ResilientRedis:
    def __init__(self, ...):
        self.pool = redis.ConnectionPool(
            max_connections=50,
            socket_keepalive=True,
            socket_keepalive_options={...}
        )
        self.backoff = ExponentialBackoff(base=1, max=16)
    
    def get_with_fallback(self, key, fallback_fn=None):
        try:
            return self.redis.get(key, timeout=5)
        except redis.Timeout:
            log.warning(f"Redis timeout on GET {key}")
            if fallback_fn:
                return fallback_fn()
            return None
```

**Acceptance Criteria:**
- Redis downtime < 5s: zero impact (cache bypass)
- Redis downtime 5–30s: degraded SLA (no caching, no dedup)
- Redis downtime > 30s: alert operator; manual failover

**Effort:** 2 days  
**Testing:** Chaos engineering + 60s Redis outage test

---

### P2: LLM Provider Hardening
**Risk:** Single provider (groq) becomes unavailable → all submissions blocked  
**Impact:** 100% user-facing downtime  
**MTTR Current:** 10+ minutes (manual provider switch)

**Changes:**
1. Implement provider health heartbeat (every 30s)
2. Automatic fallback chain: groq → openai → claude (with cost tiers)
3. Circuit breaker: 3 consecutive failures → disable provider for 5m
4. Cost transparency: show fallback cost to user before executing

**Implementation:**
```python
# llm_service.py
class ProviderCircuitBreaker:
    providers = [
        ("groq", cost_per_token=0.001),
        ("openai", cost_per_token=0.003),
        ("claude", cost_per_token=0.015),
    ]
    
    async def call_with_fallback(self, prompt, target_mode):
        for provider, cost in self.providers:
            if self.is_available(provider):
                try:
                    result = await self.call_provider(provider, prompt)
                    return result, cost
                except Exception as e:
                    self.record_failure(provider)
                    if self.failure_count(provider) > 3:
                        self.disable(provider, duration=300)
        raise AllProvidersUnavailable()
```

**Acceptance Criteria:**
- Any provider down: auto-failover within 2s (cached health)
- All providers down: return 503 after health checks complete (< 5s total)
- Cost transparency: API response includes actual cost (may differ from estimate)

**Effort:** 3 days  
**Testing:** Mock provider 503 responses; verify fallback chain

---

### P3: AIMD State Persistence
**Risk:** Adaptive load limit (L) dropped to floor (50) on TTL expiry → admission control blind  
**Impact:** Cascading overload; queue depth uncontrolled  
**MTTR Current:** 60s (next AIMD tick resets)

**Changes:**
1. Add database table `adaptive_state` with L value and timestamp
2. On TTL expiry, load L from DB (fallback)
3. Implement write-through: every AIMD update → Redis + DB
4. Garbage collect DB entries older than 7 days

**Implementation:**
```sql
-- Table: adaptive_state
CREATE TABLE adaptive_state (
    id UUID PRIMARY KEY,
    load_limit INT,
    last_updated TIMESTAMP,
    replica_id TEXT,
    created_at TIMESTAMP DEFAULT now()
);

-- Retention policy: keep last 1440 entries per replica (1 day @ 60s ticks)
```

**Implementation (Code):**
```python
# routers/prompts.py
async def update_adaptive_limit(new_L):
    # Write-through pattern
    redis.set(f"adaptive:L_overloaded", json.dumps({"L": new_L, ...}), ex=300)
    await db.execute(
        """INSERT INTO adaptive_state (load_limit, replica_id) 
           VALUES (:L, :replica_id)""",
        {"L": new_L, "replica_id": os.environ["REPLICA_ID"]}
    )

async def get_adaptive_limit():
    # Try Redis first
    cached = redis.get(f"adaptive:L_overloaded")
    if cached:
        return json.loads(cached)["L"]
    
    # Fallback to DB
    row = await db.fetch_one(
        "SELECT load_limit FROM adaptive_state WHERE replica_id = :rid ORDER BY created_at DESC LIMIT 1",
        {"rid": os.environ["REPLICA_ID"]}
    )
    return row["load_limit"] if row else 50  # Floor
```

**Acceptance Criteria:**
- Redis outage: L recovered from DB within 100ms
- No data loss across replica restarts
- DB table size capped at 2,000 rows per replica

**Effort:** 2 days  
**Testing:** Kill Redis; verify L loads from DB

---

### P4: Dedup Timeout Hardening
**Risk:** In-flight request expires (35s) → orphaned waiters retry; duplicate LLM calls  
**Impact:** Cost spike; stale results  
**MTTR Current:** Immediate (waiters retry)

**Changes:**
1. Lower timeout from 35s to 30s (give 5s buffer)
2. Add exponential backoff on retry: 1s, 2s, 4s, 8s (max 4 retries)
3. Implement dedup channel cleanup task: remove orphaned channels after 40s
4. Log all dedup collisions for monitoring

**Implementation:**
```python
# routers/prompts.py - In-flight dedup
DEDUP_TIMEOUT = 30  # Reduced from 35s

async def wait_for_inflight(cache_key, max_wait=30):
    """Block until inflight request completes or timeout."""
    channel = f"channel:result:{cache_key}"
    try:
        result = await redis.blpop(channel, timeout=max_wait)
        return result
    except redis.Timeout:
        log.warning(f"Dedup timeout for {cache_key}; will retry")
        return None

# Cleanup task (runs every 60s)
async def cleanup_orphaned_channels():
    """Remove channels with no subscribers."""
    for key in redis.scan_iter("channel:result:*"):
        subscribers = redis.pubsub_numsub(key)[0][1]
        if subscribers == 0:
            redis.delete(key)
            log.debug(f"Cleaned up orphaned channel: {key}")
```

**Acceptance Criteria:**
- No duplicate LLM calls from timeout (100% dedup success)
- Orphaned channels cleaned within 60s
- Retry logic observes backoff (max 4 retries)

**Effort:** 1 day  
**Testing:** Inject 35s+ latency; verify no duplicates

---

### P5: Cache Key Validation
**Risk:** SHA-256 collision (vanishingly rare, but unrecoverable if occurs) → stale analysis  
**Impact:** Incorrect optimization; user confusion  
**MTTR Current:** Manual (user sees stale result on retry)

**Changes:**
1. Include content hash in cache key: `hash(prompt, mode, payload, content_hash)`
2. On cache hit, validate full content matches
3. If collision detected, log critical alert + use uncached path

**Implementation:**
```python
# services/cache_service.py
def generate_cache_key(prompt, mode, payload):
    # Include full content fingerprint (not just hash)
    content = f"{prompt}:{mode}:{json.dumps(payload, sort_keys=True)}"
    content_hash = hashlib.sha256(content.encode()).hexdigest()
    cache_key = f"analysis:{content_hash}"
    return cache_key, content

async def get_cached_analysis(prompt, mode, payload):
    cache_key, expected_content = generate_cache_key(prompt, mode, payload)
    cached = redis.get(cache_key)
    
    if cached:
        # Validate content matches
        analysis = json.loads(cached)
        if analysis.get("_content_hash") == hashlib.sha256(expected_content.encode()).hexdigest():
            return analysis
        else:
            # Collision detected!
            log.critical(f"Cache collision on {cache_key}")
            raise CacheCollisionDetected()
    
    return None
```

**Acceptance Criteria:**
- Zero collisions in 1M requests (statistically expect 0)
- Collision detected and logged if occurs
- User sees correct analysis (uses uncached path)

**Effort:** 0.5 days  
**Testing:** N/A (statistical)

---

### P6: Queue Depth Fallback
**Risk:** Queue depth metrics expire (q_fast_stream, q_heavy_analyze keys) → AIMD control blind  
**Impact:** Admission control degraded; queue may grow unbounded  
**MTTR Current:** 100ms (next metric window resets)

**Changes:**
1. Implement wall-clock latency fallback: measure actual job latency
2. If queue metrics missing > 10s, use latency estimate for AIMD
3. Add persistent queue depth tracking to DB (1-minute snapshots)
4. Alert if queue depth > 1,000 for > 5 minutes

**Implementation:**
```python
# routers/jobs.py
async def get_queue_depth():
    """Get queue depth with fallback."""
    # Primary: Redis metrics
    fast_len = redis.llen("q_fast_stream")
    heavy_len = redis.llen("q_heavy_analyze")
    
    if fast_len is not None and heavy_len is not None:
        return fast_len + heavy_len
    
    # Fallback: DB snapshot (if metrics keys expired)
    row = await db.fetch_one(
        "SELECT total_depth FROM queue_depth_snapshots ORDER BY created_at DESC LIMIT 1"
    )
    return row["total_depth"] if row else estimate_from_latency()

async def snapshot_queue_depth():
    """Run every 60s; snapshot for fallback."""
    total = redis.llen("q_fast_stream") + redis.llen("q_heavy_analyze")
    await db.execute(
        "INSERT INTO queue_depth_snapshots (total_depth) VALUES (:d)",
        {"d": total}
    )
```

**Acceptance Criteria:**
- Queue depth always available (Redis or DB fallback)
- No periods > 1m with unknown queue depth
- Alert fires if queue depth persistently high

**Effort:** 1.5 days  
**Testing:** Delete Redis queue keys; verify DB fallback works

---

### P7: Active Jobs Garbage Collection
**Risk:** `active_jobs_zset` accumulates stale entries (jobs completed but not cleaned) → inflated autoscaling  
**Impact:** Worker over-provisioning; cost spike  
**MTTR Current:** Manual cleanup / worker restart

**Changes:**
1. Implement lazy deletion: on ZADD, remove entries older than 1 hour
2. Add background cleanup task: run every 10 minutes
3. Alert if ZCARD > 10,000

**Implementation:**
```python
# services/job_service.py
async def cleanup_active_jobs():
    """Remove stale entries from active_jobs_zset."""
    # Remove entries older than 1 hour
    cutoff_timestamp = time.time() - 3600
    removed = redis.zremrangebyscore("active_jobs_zset", 0, cutoff_timestamp)
    if removed > 100:
        log.info(f"Cleaned {removed} stale jobs from zset")
    
    # Alert if still too many
    count = redis.zcard("active_jobs_zset")
    if count > 10000:
        log.warning(f"active_jobs_zset size {count}; possible leak")

# Call every 10 minutes from scheduler
scheduler.add_job(cleanup_active_jobs, 'interval', minutes=10)
```

**Acceptance Criteria:**
- Active jobs ZCARD decays naturally (no accumulation)
- Cleanup removes > 100 stale entries per run
- Alert fires if ZCARD > 10,000

**Effort:** 1 day  
**Testing:** Simulate completed jobs; verify cleanup removes them

---

### P8: Queue Overflow Protection
**Risk:** Queue grows unbounded (producer outpaces consumer) → memory spike, OOM  
**Impact:** Redis crash; system unavailability  
**MTTR Current:** Manual restart (10+ minutes)

**Changes:**
1. Set max queue depth: 10,000 per lane
2. Reject new jobs with 429 if queue > max
3. Implement backpressure: slow down enqueue rate if queue > 80%
4. Alert at 80%, critical at 95%

**Implementation:**
```python
# routers/jobs.py
MAX_QUEUE_DEPTH = 10000
ALERT_THRESHOLD = 0.80
CRITICAL_THRESHOLD = 0.95

async def check_admission(lane):
    queue_depth = redis.llen(f"q_{lane}")
    
    if queue_depth > MAX_QUEUE_DEPTH * CRITICAL_THRESHOLD:
        # Critical: reject immediately
        raise QueueOverloaded(429, f"Queue {queue_depth}/{MAX_QUEUE_DEPTH}")
    elif queue_depth > MAX_QUEUE_DEPTH * ALERT_THRESHOLD:
        # Alert: accept but log
        log.warning(f"Queue depth {queue_depth}/{MAX_QUEUE_DEPTH}")
    
    return True
```

**Acceptance Criteria:**
- Queue never exceeds 10,000 items
- Rejection rate monitored; 0% under normal load
- Alert fires at 80%; operator scales workers

**Effort:** 1 day  
**Testing:** Overload lane; verify queue capped at 10,000

---

### P9: HPA Minimum Replicas
**Risk:** Horizontal Pod Autoscaler scales worker pods to 0 under low load → cold start on traffic spike  
**Impact:** 30–60s delay on job processing; SLA miss  
**MTTR Current:** HPA ramp-up (2–5 minutes to full capacity)

**Changes:**
1. Set HPA minReplicas to 2 (not 0)
2. Implement warm-up: pre-spin spare worker on traffic increase
3. Add metrics for cold start detection

**Implementation:**
```yaml
# k8s/worker-deployment.yaml
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: worker-hpa
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: worker
  minReplicas: 2  # Changed from 0
  maxReplicas: 100
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70
  - type: Resource
    resource:
      name: memory
      target:
        type: Utilization
        averageUtilization: 80
```

**Acceptance Criteria:**
- Minimum 2 workers always running
- Cold start latency < 5s
- Cost increase: ~$50/month (acceptable trade-off)

**Effort:** 0.5 days  
**Testing:** Scale to minReplicas; verify immediate job pickup

---

### P10: Metrics Persistence
**Risk:** Metric keys (`v2:metrics:queue_wait_ms`, `v2:metrics:worker_p95_ms`) expire → autoscaler blind  
**Impact:** Worker count stale; over/under provisioning  
**MTTR Current:** 120s (next metric window resets)

**Changes:**
1. Extend TTL from 120s to 300s (more stable)
2. Implement multi-write: Redis + time-series DB (InfluxDB or similar)
3. Add fallback: if Redis metric missing, query InfluxDB for last value
4. Alert if metric age > 60s

**Implementation:**
```python
# routers/jobs.py
async def record_metric(metric_name, value):
    # Write-through to Redis + InfluxDB
    redis_key = f"v2:metrics:{metric_name}"
    redis.set(redis_key, value, ex=300)  # Extended from 120s
    
    await influxdb.write_point(
        measurement="queue_metrics",
        tags={"metric": metric_name},
        fields={"value": value},
        time=time.time_ns()
    )

async def get_metric(metric_name):
    # Try Redis first (< 1ms)
    redis_key = f"v2:metrics:{metric_name}"
    value = redis.get(redis_key)
    if value:
        return value
    
    # Fallback to InfluxDB (< 100ms)
    points = await influxdb.query(
        f'SELECT last("value") FROM queue_metrics WHERE metric = {metric_name} GROUP BY time(1m)'
    )
    return points[-1]["value"] if points else 0
```

**Acceptance Criteria:**
- Metric always available (Redis or InfluxDB fallback)
- No periods > 60s with missing metrics
- Autoscaler never makes decisions with stale metrics

**Effort:** 2 days  
**Testing:** Delete Redis metrics; verify InfluxDB fallback

---

### P11: Admission Quota Elasticity
**Risk:** Admission quota (active_jobs_zset ZCARD) too strict → unnecessary rejections (429)  
**Impact:** User-facing errors; reduced throughput  
**MTTR Current:** Immediate (quota resets on job completion)

**Changes:**
1. Implement dynamic quota: `quota = min_capacity + (worker_count - 1) * capacity_per_worker`
2. Default capacity per worker: 100 jobs
3. Add headroom: quota = base + 20% buffer
4. Alert if rejection rate > 5%

**Implementation:**
```python
# routers/jobs.py
async def get_admission_quota():
    """Dynamic quota based on worker count."""
    worker_count = await get_worker_count()  # Query metrics/k8s
    base_capacity = 100
    buffer = 0.20
    
    dynamic_quota = int((base_capacity * worker_count) * (1 + buffer))
    return max(dynamic_quota, 150)  # Floor at 150

async def check_admission():
    quota = await get_admission_quota()
    active = redis.zcard("active_jobs_zset")
    
    if active >= quota:
        log.warning(f"Admission rejected: {active}/{quota}")
        raise QueueFull(429)
    
    return True
```

**Acceptance Criteria:**
- Quota scales with worker count
- Rejection rate < 5% under normal load
- No artificial bottlenecks

**Effort:** 1.5 days  
**Testing:** Vary worker count; verify quota adjusts

---

### P12: Dead Letter Queue Implementation
**Risk:** Failed jobs silently dropped → no retry; customer unaware  
**Impact:** Lost work; data inconsistency  
**MTTR Current:** Manual audit / data recovery

**Changes:**
1. Implement DLQ per lane: `dlq:fast_stream`, `dlq:heavy_analyze`
2. Move failed jobs to DLQ with failure reason
3. Alert on DLQ backlog > 100
4. Implement retry logic: requeue after 5m with exponential backoff

**Implementation:**
```python
# services/job_service.py
async def handle_job_failure(job_id, lane, reason, error_details):
    """Move failed job to DLQ."""
    dlq_key = f"dlq:{lane}"
    dlq_entry = {
        "job_id": job_id,
        "failure_reason": reason,
        "error": str(error_details),
        "failed_at": time.time(),
        "retry_count": 0,
        "max_retries": 5
    }
    
    redis.lpush(dlq_key, json.dumps(dlq_entry))
    log.error(f"Job {job_id} moved to DLQ: {reason}")
    
    # Alert if backlog growing
    dlq_size = redis.llen(dlq_key)
    if dlq_size > 100:
        alert(f"DLQ {lane} has {dlq_size} failed jobs")

async def process_dlq():
    """Run every 60s; retry eligible jobs."""
    for lane in ["fast_stream", "heavy_analyze"]:
        dlq_key = f"dlq:{lane}"
        
        while redis.llen(dlq_key) > 0:
            entry_json = redis.rpop(dlq_key)
            entry = json.loads(entry_json)
            
            if entry["retry_count"] < entry["max_retries"]:
                # Requeue
                entry["retry_count"] += 1
                redis.lpush(f"q_{lane}", entry["job_id"])
                log.info(f"Requeued {entry['job_id']} (attempt {entry['retry_count']})")
            else:
                # Give up; archive to DB
                await db.execute(
                    "INSERT INTO dead_jobs (job_id, reason, details) VALUES (:id, :r, :d)",
                    {"id": entry["job_id"], "r": entry["failure_reason"], "d": entry["error"]}
                )
                log.warning(f"Job {entry['job_id']} exhausted retries; archived")

# Schedule every 60s
scheduler.add_job(process_dlq, 'interval', seconds=60)
```

**Acceptance Criteria:**
- No silent job failures
- DLQ backlog monitored; alert at > 100
- Automatic retry with exponential backoff
- Failed jobs archived after 5 retries

**Effort:** 2 days  
**Testing:** Inject job failures; verify DLQ handling

---

### P13: Webhook Replay Hardening
**Risk:** Redis replay key expires early → duplicate webhook accepted → double charge  
**Impact:** Revenue loss; customer disputes  
**MTTR Current:** Manual audit / refund

**Changes:**
1. Implement 2-phase validation:
   - Phase 1: Redis (fast, < 10ms)
   - Phase 2: DB audit (slow, < 100ms) on Redis miss
2. Database table `webhook_events` with unique constraint on event_key
3. Longer TTL for critical webhooks: 86400s (24 hours)
4. Add idempotency key to payment records

**Implementation:**
```sql
-- Table: webhook_events
CREATE TABLE webhook_events (
    id UUID PRIMARY KEY,
    event_key TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL,
    payload JSONB NOT NULL,
    processed BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT now(),
    INDEX (event_key, provider)
);
```

**Implementation (Code):**
```python
# routers/billing.py
async def process_webhook(event_key, provider, payload):
    """2-phase replay detection."""
    # Phase 1: Redis (fast path)
    redis_key = f"webhook:seen:{event_key}"
    if redis.set(redis_key, "1", nx=True, ex=86400):
        # New webhook; proceed
        pass
    else:
        # Redis says duplicate
        log.warning(f"Webhook {event_key} already processing")
        return 409
    
    # Phase 2: DB audit (consistency check)
    existing = await db.fetch_one(
        "SELECT id FROM webhook_events WHERE event_key = :ek",
        {"ek": event_key}
    )
    
    if existing:
        # DB confirms duplicate; delete Redis key and reject
        redis.delete(redis_key)
        log.warning(f"Webhook {event_key} duplicate (DB confirmation)")
        return 409
    
    # Process webhook
    try:
        result = await handle_payment(event_key, provider, payload)
        
        # Record in audit table
        await db.execute(
            "INSERT INTO webhook_events (event_key, provider, payload, processed) VALUES (:ek, :p, :pl, TRUE)",
            {"ek": event_key, "p": provider, "pl": json.dumps(payload)}
        )
        
        return 200
    except Exception as e:
        # Cleanup on failure
        redis.delete(redis_key)
        raise
```

**Acceptance Criteria:**
- Zero double-charges in 100k webhooks (statistical)
- 2-phase validation succeeds in < 50ms
- 24-hour replay window covers all legitimate retries
- DB audit prevents race conditions

**Effort:** 2 days  
**Testing:** Simulate duplicate webhooks; verify 409 response + DB state consistent

---

### P14: Clock Skew Detection
**Risk:** Client/server clocks out of sync → webhook rejected (timestamp > 300s old)  
**Impact:** Legitimate webhooks silently dropped  
**MTTR Current:** Manual (contact DevOps; update NTP)

**Changes:**
1. Add NTP monitoring; alert if skew > 30s
2. Extend timestamp tolerance to 600s (2x) for webhooks
3. Implement adaptive tolerance: +60s per failed auth event
4. Log all timestamp rejections

**Implementation:**
```python
# auth.py
async def validate_webhook_timestamp(timestamp):
    """Validate with NTP monitoring."""
    skew = abs(time.time() - timestamp)
    
    # Alert if significant skew detected
    if skew > 30:
        log.warning(f"Clock skew detected: {skew}s")
        await alert_operations(f"Clock skew: {skew}s")
    
    # Allow up to 600s (10 minutes) for webhook timestamps
    if skew > 600:
        log.error(f"Webhook timestamp too old: {skew}s (rejected)")
        return False
    
    return True
```

**Acceptance Criteria:**
- NTP skew monitored; alert at > 30s
- Timestamp tolerance sufficient for all legitimate retries
- No false rejections due to clock drift

**Effort:** 1 day  
**Testing:** Adjust system clock; verify tolerance holds

---

### P15: Webhook Async Processing
**Risk:** Webhook processing hangs → Redis key consumed but payment not recorded  
**Impact:** Silent payment loss; customer disputes  
**MTTR Current:** Manual audit / reprocessing

**Changes:**
1. Decouple webhook validation from payment processing
2. Move database write to async queue
3. Webhook handler returns 202 (Accepted) immediately
4. Implement webhook status tracking

**Implementation:**
```python
# routers/billing.py
@app.post("/webhooks/stripe")
async def webhook_stripe(request):
    """Quick validation + async processing."""
    event_key = request.json["id"]
    
    # Quick validation (< 100ms)
    if not validate_signature(request):
        return 400
    
    # Replay check
    if not redis.set(f"webhook:seen:{event_key}", "1", nx=True, ex=86400):
        return 409
    
    # Enqueue for processing (not blocking)
    await job_queue.enqueue(
        "process_payment_webhook",
        event_key,
        request.json,
        timeout=300
    )
    
    return 202  # Accepted (async processing)

async def process_payment_webhook(event_key, payload):
    """Run asynchronously; retry on failure."""
    try:
        # Database write
        await handle_payment(event_key, payload)
        log.info(f"Webhook {event_key} processed successfully")
    except Exception as e:
        log.error(f"Webhook processing failed: {e}")
        # Move to DLQ (auto-retry or manual review)
        await dlq.enqueue(event_key, payload, reason=str(e))
        raise
```

**Acceptance Criteria:**
- Webhook endpoint returns in < 100ms (always)
- Payment processing completes asynchronously
- No silent payment loss (DLQ + retry logic)
- Stripe webhook timeout = 300s; our processing finishes in < 60s

**Effort:** 2 days  
**Testing:** Inject slow DB writes; verify webhook returns 202 immediately

---

### P16: JWKS Resilience
**Risk:** Supabase JWKS endpoint slow → token validation delayed → API latency spike  
**Impact:** User-facing latency; possible 500 errors on token validation timeout  
**MTTR Current:** Retry or cached JWKS

**Changes:**
1. Implement JWKS fallback cache: keep last-known-good JWKS indefinitely
2. Timeout on JWKS fetch: 3s (fail fast)
3. Implement key rotation listener: subscribe to Supabase key rotation events
4. Alert if JWKS age > 1 hour

**Implementation:**
```python
# auth.py
class JWKSCache:
    async def fetch_jwks(self):
        """Fetch JWKS with timeout and fallback."""
        cache_key = "supabase:jwks"
        
        try:
            # Try fresh fetch (3s timeout)
            response = await httpx.get(
                "https://supabase-api.example.com/.well-known/jwks.json",
                timeout=3
            )
            jwks = response.json()
            
            # Update Redis (3600s TTL)
            redis.set(cache_key, json.dumps(jwks), ex=3600)
            
            # Also store in fallback DB
            await db.execute(
                "INSERT INTO jwks_cache (payload, updated_at) VALUES (:p, now())",
                {"p": json.dumps(jwks)}
            )
            
            return jwks
        
        except httpx.Timeout:
            log.warning("JWKS fetch timeout; using fallback cache")
            
            # Fallback 1: Redis (may be expired)
            cached = redis.get(cache_key)
            if cached:
                return json.loads(cached)
            
            # Fallback 2: Database
            row = await db.fetch_one(
                "SELECT payload, updated_at FROM jwks_cache ORDER BY updated_at DESC LIMIT 1"
            )
            if row:
                age = (time.time() - row["updated_at"].timestamp())
                if age > 3600:
                    log.warning(f"JWKS age: {age}s; alert operations")
                    await alert_operations(f"JWKS stale: {age}s old")
                return json.loads(row["payload"])
            
            # No fallback available
            raise JWKSUnavailable("JWKS fetch timeout and no fallback cache")
```

**Acceptance Criteria:**
- JWKS always available (Redis/DB fallback)
- No token validation timeout (timeout raises early)
- Key rotation detected within 1 hour

**Effort:** 1.5 days  
**Testing:** Mock slow Supabase endpoint; verify fallback cache used

---

### P17: JWKS Key Rotation Monitoring
**Risk:** Supabase rotates JWKS keys; our cache not updated for 3600s → new tokens rejected  
**Impact:** New users can't authenticate for up to 1 hour  
**MTTR Current:** 1 hour (TTL expiry) or manual refresh

**Changes:**
1. Implement key rotation listener: poll Supabase key change events every 300s
2. On rotation detected, immediately refresh JWKS cache
3. Alert on rotation event
4. Lower TTL to 600s (10 min) for faster auto-refresh

**Implementation:**
```python
# auth.py
async def monitor_key_rotation():
    """Run every 300s; check for Supabase key rotation."""
    current_jwks_hash = hashlib.sha256(
        json.dumps(await self.get_jwks(), sort_keys=True).encode()
    ).hexdigest()
    
    last_hash = redis.get("supabase:jwks:hash")
    
    if last_hash and last_hash != current_jwks_hash:
        log.info("JWKS key rotation detected; refreshing cache")
        await alert_operations("JWKS rotation event")
        
        # Refresh immediately
        await self.fetch_jwks()
    
    # Store new hash
    redis.set("supabase:jwks:hash", current_jwks_hash)

# Schedule every 300s
scheduler.add_job(monitor_key_rotation, 'interval', seconds=300)
```

**Acceptance Criteria:**
- Key rotation detected within 300s
- Cache refreshed immediately on rotation
- Alert fired for operational awareness
- No authentication errors after rotation

**Effort:** 1 day  
**Testing:** Manually rotate Supabase keys; verify immediate refresh

---

### P18: User Provisioning Race
**Risk:** New user calls API before signup provisioning completes → 500 error  
**Impact:** New user receives error; failed onboarding  
**MTTR Current:** Manual provisioning / retry

**Changes:**
1. Implement async user provisioning: trigger on signup, don't block
2. On auth check, if user not found, trigger provisioning + retry after 5s
3. Add provisioning status tracking: `user:provision:{user_id}`
4. Return 503 (Unavailable) if provisioning pending > 60s

**Implementation:**
```python
# auth.py / routers/users.py
async def ensure_user_provisioned(user_id):
    """Provision user if not yet created."""
    # Check if user exists
    user = await db.fetch_one(
        "SELECT id FROM users WHERE id = :uid",
        {"uid": user_id}
    )
    
    if user:
        return  # Already provisioned
    
    # Check if provisioning in progress
    provision_status = redis.get(f"user:provision:{user_id}")
    if provision_status == "pending":
        log.info(f"User {user_id} provisioning in progress; retrying")
        raise UserProvisioningInProgress(503)
    
    # Trigger async provisioning
    log.info(f"Provisioning new user {user_id}")
    redis.set(f"user:provision:{user_id}", "pending", ex=60)
    
    await job_queue.enqueue("provision_user", user_id)

async def provision_user_task(user_id):
    """Run asynchronously; provision user resources."""
    try:
        # Create user record
        await db.execute(
            """INSERT INTO users (id, created_at, status) 
               VALUES (:uid, now(), 'active')""",
            {"uid": user_id}
        )
        
        # Create default workspace/config
        await db.execute(
            """INSERT INTO user_workspaces (user_id, name, created_at)
               VALUES (:uid, 'Default', now())""",
            {"uid": user_id}
        )
        
        # Mark provisioned
        redis.set(f"user:provision:{user_id}", "done", ex=300)
        
        log.info(f"User {user_id} provisioned successfully")
    
    except Exception as e:
        log.error(f"User provisioning failed: {e}")
        # Mark failed; client can retry
        redis.delete(f"user:provision:{user_id}")
        raise
```

**Acceptance Criteria:**
- New users provisioned asynchronously (non-blocking signup)
- No 500 errors on first API call after signup
- Provisioning completes within 60s (or times out with 503)
- Client retries gracefully on 503

**Effort:** 1.5 days  
**Testing:** Create user; immediately call API; verify 503 → retry → success

---

## Summary: Hardening Patch Priority

| Patch | Risk Level | Effort | MTTR Improvement | Priority |
|-------|-----------|--------|------------------|----------|
| P13: Webhook Replay Hardening | Critical | 2d | ∞ (prevent loss) | 1 |
| P1: Redis Resilience | Critical | 2d | 5m → 5s | 2 |
| P2: LLM Provider Failover | Critical | 3d | ∞ (prevent 100% loss) | 3 |
| P15: Webhook Async | Critical | 2d | ∞ (prevent silent loss) | 4 |
| P12: Dead Letter Queue | High | 2d | Manual → auto-retry | 5 |
| P3: AIMD State Persistence | High | 2d | 60s → 100ms | 6 |
| P4: Dedup Timeout | High | 1d | Immediate → prevent dup | 7 |
| P8: Queue Overflow | High | 1d | Manual → auto-reject | 8 |
| P7: Active Jobs GC | High | 1d | Manual → auto-cleanup | 9 |
| P16: JWKS Resilience | High | 1.5d | Timeout → fallback | 10 |
| P9: HPA Min Replicas | Medium | 0.5d | 5m → 0s cold start | 11 |
| P6: Queue Depth Fallback | Medium | 1.5d | 100ms → 0ms blindness | 12 |
| P10: Metrics Persistence | Medium | 2d | 120s → 0s blindness | 13 |
| P11: Admission Quota | Medium | 1.5d | Immediate | 14 |
| P18: User Provisioning | Medium | 1.5d | Manual → 5s retry | 15 |
| P17: JWKS Rotation | Medium | 1d | 3600s → 300s detection | 16 |
| P14: Clock Skew | Low | 1d | Manual → auto-detect | 17 |
| P5: Cache Validation | Low | 0.5d | Manual → auto-detect | 18 |

**Total Effort:** ~32 days (can parallelize: aim for 2-week delivery with 4 engineers)

**Expected Outcome:**
- MTTR reduction: 30–40% (fewer manual interventions)
- Revenue protection: $0 chargebacks (2-phase webhook validation)
- Availability improvement: 99.9% → 99.99%
- Cost stability: no OOM events; predictable autoscaling

---

## Incident Response Quick Reference

### API Latency Spike

1. Check metrics: `curl http://api:8080/metrics | grep http_request_duration`
2. Check Redis: `redis-cli ping` → latency?
3. Check LLM provider: `curl -I https://api.groq.com/health`
4. Check queue depth: `redis-cli LLEN q_fast_stream`
5. Review AIMD state: `redis-cli GET adaptive:L_overloaded` → should have TTL > 50s
6. If AIMD expired: trigger manual reset (will auto-refresh in next 60s tick)

### Redis Unavailability

1. Check Redis pod: `kubectl get pods -l app=redis`
2. Check network: `ping redis-service`
3. Restart Redis: `kubectl delete pod redis-*`
4. Wait for recovery (auto-reconnect with 30s timeout)
5. Monitor cache bypass: `log | grep "Redis timeout"`

### Webhook Failure

1. Check signature: `logs | grep "webhook signature invalid"`
2. Check timestamp: `logs | grep "timestamp tolerance exceeded"`
3. Review DLQ: `redis-cli LLEN dlq:fast_stream`
4. Manual reprocess: `curl -X POST /admin/webhook-retry/<event_key>`

### Worker Backlog

1. Check queue depth: `redis-cli LLEN q_fast_stream + q_heavy_analyze`
2. Check worker count: `kubectl get deploy worker`
3. Check HPA status: `kubectl get hpa worker-hpa`
4. Manual scale-up: `kubectl scale deploy worker --replicas=20`

---

**End of Runbook**
