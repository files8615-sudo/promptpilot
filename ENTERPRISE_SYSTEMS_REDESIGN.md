# Enterprise AI Runtime Governance Platform: Redesign & Hardening Specification

This document provides the definitive systems architecture design and production-hardening specification for the **Enterprise AI Runtime Governance Platform**. It details the engineering designs, mathematical bounds, and architectural transformations implemented to achieve **Fortune-10 deployment readiness, trillion-event survivability, and absolute operational correctness**.

---

## Architecture Roadmap & Focus Domains

```mermaid
graph TD
    subgraph Edge Layer (VS Code Extension Sandbox)
        VSCode[VS Code Workspace Panel]
        SanIPC[Signed IPC Bridge & Volatile Session Token]
        DoubleGate[Interactive Human Confirmation Gate]
        VSCode --> SanIPC --> DoubleGate
    end

    subgraph Mesh Layer (Istio Network Security)
        Envoy[Envoy Sidecar Proxy]
        mTLS[Strict mTLS & SPIFFE Attestation]
        Egress[Egress Allowlist & Retry Budgets]
        Envoy --> mTLS --> Egress
    end

    subgraph Service Layer (FastAPI Decoupled Runtime)
        FastAPI[FastAPI Application Node]
        PoolBP[Backpressure Queue Middleware]
        PPE[Bounded ProcessPoolExecutor]
        RustPyO3[Rust/PyO3 Preprocessor Hook]
        gRPC[gRPC Sidecar Microservice]
        
        FastAPI --> PoolBP --> PPE
        PPE -.-> RustPyO3
        PPE -.-> gRPC
    end

    subgraph Storage Layer (Decomposed Cache & Ledger)
        PG[PostgreSQL DB]
        Advisory[PG Advisory Locks / transaction-level fencing]
        Ledger[Double-Entry Balance Ledger / CAS Fencing]
        RedisDecomp[Redis Connection Decomposition]
        
        RedisDecomp --> QueuePool[Queue Pool]
        RedisDecomp --> CachePool[Cache Pool]
        RedisDecomp --> LockPool[Lock Pool]
        RedisDecomp --> PubSubPool[PubSub Pool]
        RedisDecomp --> BillingPool[Billing Pool]
        
        PG --> Advisory --> Ledger
    end

    DoubleGate --> Envoy
    Envoy --> FastAPI
    FastAPI --> RedisDecomp
    FastAPI --> PG
```

---

## 1. FastAPI Event-Loop Decoupling & Backpressure

### The Problem
CPU-heavy workloads (regex syntax scanning, policy execution, AST tokenization) executed inline inside cooperative multitasking environments (like FastAPI's `asyncio` event loop) steal execution cycles from network IO operations, leading to severe latency spikes and eventual loop starvation.

### Bounded Process Isolation Design
To solve this, we introduced the `ProcessPoolManager` (`services/async_runtime/process_pool.py`). This engine decouples CPU-bound workloads into a bounded `ProcessPoolExecutor` with:
- **Event-Loop Safety:** A strict semaphore ceiling (`asyncio.Semaphore`) guarding the input queue size to enforce immediate backpressure.
- **Immediate Rejection:** FastAPI middleware (`api.py`) inspects queue load and proactively rejects requests with `HTTP 429 Too Many Requests` when the semaphore capacity is fully saturated, protecting memory from unbounded buffer queues.

### Evolutionary Path: Rust (PyO3) & gRPC Preprocessing
For planetary scale, Python process pooling incurs heavy serialization/deserialization penalties (`pickle` IPC overhead). The system architecture specifies a two-step migration:
1. **PyO3/Rust C-Extensions:** Shift regex parsing and AST validation directly to memory-safe compiled Rust libraries loaded as native Python binaries (e.g. `rust_preprocessor_hook`).
2. **gRPC Preprocessing Sidecars:** Completely offload token calculations to an external Go/Rust sidecar via high-throughput gRPC over Unix domain sockets, bypassing the Python VM altogether.

---

## 2. Redis Connection Decomposition

### The Problem
Sharing a single Redis client pool across queue streaming, caching, session storage, locking, and billing transactions causes head-of-line blocking, connection depletion, and database-level eviction conflicts under high concurrency.

### Architectural Solution
We decomposed the unified Redis client access in `shared_state.py` into **five isolated connection pools**, each tuned with strict configuration parameters:

| Pool Name | Purpose | Eviction Policy | Persistence Profile |
| :--- | :--- | :--- | :--- |
| `Queue Redis` | Stream ingestion, worker queues | `noeviction` | Append-Only File (AOF) fsync every sec |
| `Cache Redis` | Semantic prompt & schema caching | `volatile-lru` | Disabled (RAM-only) |
| `Lock Redis` | Distributed coordinate safety | `noeviction` | RDB snapshots |
| `PubSub Redis` | WebSocket event distribution | `noeviction` | Disabled |
| `Billing Redis` | Balance buffers, cost streams | `noeviction` | AOF + RDB Dual |

---

## 3. Strong Consensus Locking (PostgreSQL Advisory Locks)

### The Problem
Under severe network partition events, Redlock (based on Redis time-synchronization assumptions) fails due to clock drift, JVM/Python garbage collection pauses, or split-brain replication delays.

### ACID-Backed Pessimistic Coordination
We introduced the `postgresql_advisory_lock` async context manager in `shared_state.py`. 
- **Hash-Keyed Advisory Locks:** Uses PostgreSQL's transactional advisory lock `pg_advisory_xact_lock` mapping lock string keys deterministically using `SHA-256` key hashing.
- **Auto-Fencing:** Lock release is bound directly to the database transaction lifecycle (`COMMIT/ROLLBACK`), ensuring that even if an execution node crashes, the database engine guarantees lock release, eliminating lock-leakage deadlocks.
- **Migration Plan:** Critical state transitions and global financial account reconciliation migrate from Redis Redlock coordinates entirely to Postgres Advisory Locks, utilizing a sequence-based fencing token to invalidate out-of-order writes.

---

## 4. Double-Entry Ledger Authority

### The Problem
Using floating-point numbers (`float`) in financial ledgers introduces precision drift and cumulative rounding errors, creating arbitrage windows for billing exploits under high transaction concurrency.

### Zero-Float Immutable Ledger Design
We implemented a strongly consistent fintech ledger (`services/billing/fintech_ledger.py`):
- **Absolute Precision:** Enforces Python `Decimal` instances across all balance, debit, credit, and cost calculation paths.
- **Immutable Ledger Schema (WAL):** Transactions are recorded solely as immutable debit/credit row records. Account balances are derived mathematically, creating a complete audit trail.
- **Compare-and-Swap (CAS):** Ledger updates apply Optimistic Concurrency Control (CAS fencing) inside the PostgreSQL Advisory Lock scope, verifying that the wallet's `version` has not incremented since retrieval, ensuring double-spend immunity:
  $$\text{Update Wallet SET balance} = \text{new\_balance}, \text{version} = \text{version} + 1 \text{ WHERE id} = \text{wallet\_id} \text{ AND version} = \text{expected\_version}$$

---

## 5. Zero-Trust VS Code Extension IPC Sandbox

### The Problem
VS Code Webview panels communicate with the host extension via `postMessage`. Malicious prompts or poisoned repositories can inject script commands to execute arbitrary local code or read workspace directories.

### Sandbox Architecture Design
We implemented a robust zero-trust security boundary (`extension-vscode/src/security/sandboxIPC.ts`):
- **Cryptographic Command Attestation:** The webview client signs each command payload using a high-entropy session key generated at start-up. The host extension validates this signature (`HMAC-SHA256`) before dispatching commands.
- **Volatile Token Lifecycle:** Avoids `localStorage` and `cookie` caches by storing authentication signatures solely in non-persisted volatile JS memory.
- **Double-Prompt Interactive Barrier:** High-risk operations (terminal execution, directory deletions, git commits) require manual verification through an interactive prompt overlay:

```
[Webview Request] ──> [Sign with Session Token]
                           │
                           ▼
                  [Verify Host Key] ──> [Is High-Risk?] ─(Yes)─> [Interactive UI Confirm Overlay]
                                                                        │
                                                                      (Approve)
                                                                        │
                                                                        ▼
                                                                [Execute Command]
```

---

## 6. Istio mTLS & Egress Rules

### The Problem
Unauthorized lateral movement within the Kubernetes cluster allows compromised workloads to access critical billing/governance services. Uncontrolled external API calls invite prompt-injection data exfiltration.

### Policy Enforcement Rules (`istio_mesh_policy.yaml`)
- **STRICT mTLS:** Configures `PeerAuthentication` requiring mutual TLS across the service mesh.
- **SPIFFE/SPIRE Workload Attestation:** Restricts namespace communication using cryptographically verifiable workload identifiers.
- **Envoy Egress Allowlist:** Limits outbound HTTPS traffic strictly to declared model providers (OpenAI, Anthropic, Groq) via Istio `ServiceEntry` definitions:

```yaml
apiVersion: networking.istio.io/v1beta1
kind: ServiceEntry
metadata:
  name: external-model-providers
spec:
  hosts:
  - api.openai.com
  - api.anthropic.com
  ports:
  - number: 443
    name: https
    protocol: TLS
  resolution: DNS
```

---

## 7. Retry & Backpressure Governance

### The Problem
When downstream APIs suffer outages, upstream retries without coordination create a "thundering herd" effect, triggering a cascading crash.

### Mathematically Bounded Resilience
- **Exponential Jitter:** Implements exponential backoff with full random jitter:
  $$\text{Delay} = \text{Random}(0, \min(T_{\text{max}}, T_{\text{base}} \times 2^{\text{attempt}}))$$
- **Token-Bucket Circuit Breaker:** Keeps retry budgets strictly under 10% of overall throughput. If the failure rate breaches this budget, the circuit breaker trips immediately to isolate downstream services.
- **Topological Constraints:** Retries are strictly forbidden at nested intermediate layers, resolving cascading system bottlenecks.

---

## 8. Telemetry Cost Control & W3C Tracing

### The Problem
Collecting verbose traces for trillions of healthy requests generates unsustainable storage bills, while dropping error spans limits diagnostic capabilities.

### Telemetry Economics Architecture (`telemetry/trace_continuity.py`)
- **W3C Traceparent Continuity:** Propagates standard `traceparent` headers across HTTP calls, WebSockets, and Redis Streams.
- **Adaptive Tail-Based Sampling:** Evaluates the request state at the boundary before trace export:
  - **100% Retention:** Retains all error spans and latency violations (SLA breach metrics).
  - **99% Probabilistic Drop:** Drops 99% of successful, fast requests to contain tracing storage costs.
- **Compression:** Compresses span payloads at local nodes before sending them to the central OpenTelemetry collector.

---

## Verification & Mathematical Proofs

We have constructed a verification harness (`formal_methods/formal_proof_harness.py`) and a test suite (`tests/test_systems_hardening.py`) verifying these invariants mathematically:
1. **Queue Convergence Proof:** Validates that queues split by a network partition reconcile without conflict to an identical topological order.
2. **Ledger Balance Invariance:** Proves that across thousands of concurrent balance debits/credits, the sum of all accounts maintains zero leakage.
3. **Logarithmic Retry Bounds:** Proves that exponential jitter delay scales within the safe logarithmic upper boundary.
