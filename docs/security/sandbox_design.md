**Sandbox Design (Initial stub + Migration Path)**

Goals:
- Strong filesystem isolation, limited syscall surface, CPU/memory quotas, network egress controls, and auditability.

Initial Implementation (in this commit):
- `services.sandbox.sandbox_runner.run_code_in_sandbox`: tempdir-based isolated process run with minimal environment and timeout. Controlled by `SANDBOX_ENABLED`.

Production Upgrade Path:
- Replace process-based stub with one of:
  - Unprivileged containers with user namespaces + seccomp (gVisor, Kata Containers).
  - WASM runtime (Wasmtime/WASI) with deterministic resource limits.
  - Dedicated sandboxing service (separate k8s pool) with strict IAM.

Controls to add:
- Use image allowlist, code hashing, and pre-run static analysis.
- Enforce attestation and immutable audit logs.
- Instrument resource metering and per-tenant quotas.
