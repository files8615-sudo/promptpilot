**Runtime Security Architecture**

Overview:
- Enforce explicit trust boundaries between clients, extensions, and backend services.
- Centralize policy decisions in a Policy Enforcement Gateway (PDP/PIP) that evaluates requests and returns allow/deny with rationale.
- Use capability-scoped tokens for tool/service invocations; standard JWTs remain for user identity.
- Execute untrusted code in sandboxed workers; record attestations for each execution.

Components:
- API Gateway (FastAPI): request ingress, tenant extraction, emergency kill-check, auth verification.
- Zero-trust Auth Layer: validate JWTs via JWKS, verify capability tokens, signed tool verification.
- Policy Gateway: evaluate policies (OPA/Rego) synchronously before sensitive operations.
- Sandbox Workers: isolated execution of code edits and extensions (container/WASM-backed).
- Attestation Store: immutable log of signed execution metadata.

Data Flows:
1. Client -> API Gateway: Authorization header (JWT) or capability token for service calls; tool-signed headers for tool invocations.
2. API Gateway -> Policy Gateway: decision request (who, tenant, caps, action, resource).
3. If allowed, API Gateway enqueues execution job to Sandbox Worker with signed attestation hook.
4. Sandbox Worker runs confined process, records attestation to Attestation Store, and returns result.
