# ADR 0001: Adopt Strict Platform Modules

**Date:** 2026-05-30
**Status:** Accepted
**Context:** 
As the Prompt Intelligence platform scaled to support enterprise requirements (Governance, Billing, Telemetry, Federation), the repository suffered from severe structural sprawl. New engineers faced extreme cognitive load trying to understand where routing ended and billing began. Furthermore, circular dependencies were emerging between the observability stack and the fast-path routing engine, creating catastrophic failure risks.

**Decision:**
We will strictly partition the codebase into five isolated Platform Modules:
1. `runtime-core`: Fast-path routing and escalation.
2. `governance-core`: Policies, provenance, and configuration state.
3. `ops-core`: Telemetry, drift detection, and incident response.
4. `enterprise-core`: Quotas, federation, and commercial boundaries.
5. `intelligence-core`: Economics, benchmarking, and Copilot diagnostics.

Modules are forbidden from directly importing internal classes from each other. All cross-module communication must route through the Unified `ControlPlane` API or asynchronous event buses.

**Consequences:**
- **Positive:** Massive reduction in cognitive load. Clear ownership boundaries for the `CODEOWNERS` file. Complete isolation of the fast-path router from observability failures.
- **Negative:** Slightly increased overhead when writing new features that span multiple modules, as explicit interfaces must be defined in the `ControlPlane`.
