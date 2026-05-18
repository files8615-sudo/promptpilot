# Distributed Systems Architecture & Runtime Analysis

**Scope:** AI-Agent Runtime Lifecycle (Client to LLM Provider)
**Role:** Principal Distributed-Systems Architect

---

## 1. Execution Topology & Lifecycle Maps

### 1.1 Core Execution Topology

```mermaid
graph TD
    %% Clients
    VSC[VSCode Extension] -->|WSS / HTTPS| API_GW[API Gateway / LB]
    BEXT[Browser Extension] -->|WSS / HTTPS| API_GW
    
    %% Gateway & API Layer
    API_GW -->|HTTP/2| FASTAPI[FastAPI Services]
    API_GW -->|WebSocket| WS_MGR[WebSocket Manager]
    
    %% Middleware & State
    FASTAPI -.->|Trace / Span| OTEL[OpenTelemetry Collector]
    FASTAPI <-->|Sync/Cache| REDIS_CACHE[(Redis Cache)]
    FASTAPI <-->|Push| REDIS_QUEUE[(Redis Queue)]
    WS_MGR <-->|Subscribe| REDIS_PUBSUB[(Redis Pub/Sub)]
    FASTAPI <-->|Persist| PGSQL[(PostgreSQL Primary)]
    
    %% Worker Plane
    REDIS_QUEUE <-->|Pop| WORKER_POOL[Worker Fleet]
    WORKER_POOL -->|Publish| REDIS_PUBSUB
    WORKER_POOL <-->|Read| PGSQL_RO[(PostgreSQL Replica)]
    
    %% External Dependencies
    WORKER_POOL <-->|gRPC / HTTP| LLM[LLM Providers: OpenAI/Groq]
    WORKER_POOL <-->|Spawn| TOOL_EXEC[Local/Remote Tool Execution]
```

### 1.2 Async Boundary Tracing
* **Client to Gateway:** WSS/HTTPS over TCP/IP. Bounded by gateway timeouts and TCP keepalives.
* **Gateway to FastAPI:** Async ASGI interface (Uvicorn). Bounded by connection pool sizes and worker limits.
* **FastAPI to DB/Redis:** Fully async (`asyncpg`, `redis.asyncio`). Event loop pauses on await.
* **Worker to Tool Execution:** **CRITICAL BOUNDARY.** Tool execution (like shell commands or AST parsing) is inherently blocking/CPU-bound. Must be offloaded to `concurrent.futures.ThreadPoolExecutor` or `ProcessPoolExecutor` to prevent event-loop starvation in the async workers.
* **Worker to LLM:** Async HTTP (`httpx` or provider-specific async SDKs). 

### 1.3 WebSocket Lifecycle Flow
1. **Handshake:** WSS upgrade request via API Gateway.
2. **Auth:** `token` validated via OIDC/JWT in connection params. If invalid, `401/403` drop.
3. **Session Genesis:** FastAPI allocates a connection object, stores the connection mapping in local memory, and registers the connection ID in Redis Pub/Sub to allow distributed broadcasting.
4. **Ping/Pong:** Gateway handles TCP keep-alives; FastAPI handles application-level pings to detect zombie connections.
5. **Teardown:** On disconnect, FastAPI removes local memory references, unregisters from Redis PubSub, and gracefully flushes pending events.

### 1.4 Thread Ownership & Orchestration
* **Network I/O:** Owned entirely by the `asyncio` event loop.
* **LLM Streaming:** Owned by the event loop, yielding chunks asynchronously.
* **Local Tool Execution:** Owned by OS threads/processes isolated from the network loop.
* **Queue Fanout:** API services push to `Redis List` or `Stream`. Worker pods pull batches. For streaming LLM responses back to the client, the Worker publishes tokens to a `Redis PubSub` channel matching the Client's `session_id`.

---

## 2. Risk Identification & Failure Propagation Analysis

### 2.1 Hidden SPOFs (Single Points of Failure)
* **WebSocket Manager State:** If WebSocket connections are held in stateful memory on a single FastAPI pod, load balancer scaling will break streams. *Remediation implemented via Redis PubSub bridging.*
* **OpenTelemetry Collector:** If the OTEL collector blocks or goes down, it can back up the FastAPI network buffers if spans aren't buffered or dropped gracefully.

### 2.2 Race Conditions
* **Simultaneous Context Edits:** If the VSCode extension and the Browser extension submit context updates to the same `session_id` simultaneously, the final state in DB/Redis might overwrite unpredictably.
* **Tool-State Corruption:** Multiple agents running parallel tool commands (e.g., file writes) can corrupt the local filesystem if locks are not applied at the OS level.

### 2.3 Deadlock Risks
* **DB Connection Pool Starvation:** If workers initiate a DB transaction, then await a long-running LLM call before committing, the connection pool will exhaust rapidly under load, causing cascading deadlocks across the system.

### 2.4 Event-Loop Starvation & Memory Leaks
* **Event-Loop Starvation:** Executing a large regex, heavy JSON parsing, or synchronous OS tools (like `grep` or `git`) directly in an `async def` function blocks the thread, causing all parallel API requests on that pod to stall.
* **Websocket Exhaustion / Leaks:** If a client drops the TCP connection ungracefully (e.g., laptop goes to sleep) without sending a Close frame, the WebSocket connection might remain in memory indefinitely, leaking file descriptors until the pod crashes (OOM or `ulimit` exhaustion).

### 2.5 Provider Timeout Cascades
* **Scenario:** An LLM provider (e.g., OpenAI) experiences extreme degradation. API calls take 120s instead of 2s. 
* **Impact:** Workers hang waiting for bytes. The Redis queue fills up instantly. Clients retry, exacerbating the queue congestion. System enters a retry storm.

---

## 3. Production-Grade Remediation Architecture

### 3.1 Strict Separation of IO-Bound and CPU-Bound Work
* **Implementation:** Wrap all Tool Executions and AST parsing in `asyncio.to_thread()` or pass them to a dedicated Celery/RQ worker queue (`tool-queue`) running on compute-optimized nodes.
* **Benefit:** Eliminates Event-Loop Starvation.

### 3.2 Database Transaction Boundaries (Anti-Deadlock)
* **Implementation:** **Never await external I/O inside a database transaction.** 
  * *Bad:* `BEGIN -> fetch state -> Await LLM -> Update state -> COMMIT`.
  * *Good:* `Fetch state` -> `Await LLM` -> `BEGIN -> Update state -> COMMIT`.
* **Benefit:** DB connections are held for milliseconds, preventing pool exhaustion.

### 3.3 Bulkhead & Circuit Breaker Pattern (Timeout Cascades)
* **Implementation:** Deploy distributed Circuit Breakers (using Redis). If `provider=openai` yields 10 timeouts in 1 minute, the circuit trips. Subsequent requests fail-fast natively or seamlessly route to the `provider=groq` fallback pool.
* **Benefit:** Prevents queue congestion and protects worker fleet capacity.

### 3.4 WebSocket Heartbeat & Garbage Collection
* **Implementation:** Implement strict `ping_interval=20` and `ping_timeout=20` on all WSS connections. If a client fails to pong, the server aggressively tears down the socket, explicitly freeing the file descriptor and memory.
* **Benefit:** Prevents memory leaks and file-descriptor exhaustion from ghost clients.

### 3.5 Backpressure & Token Bucket Admission Control
* **Implementation:** In front of the API Gateway or FastAPI ingress, utilize an active Token Bucket algorithm (`RATE_LIMIT_REJECTIONS` tracked). Additionally, monitor `queue_depth`. If `queue_depth > MAX_CAPACITY`, API endpoints begin returning HTTP `429 Too Many Requests` (Shedding load) with a `Retry-After` header.
* **Benefit:** The system degrades predictably rather than experiencing hard crashes during viral usage spikes.
