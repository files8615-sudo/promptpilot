# Prompt Intelligence: Platform Modules Architecture

To prevent dependency chaos and repository sprawl, the codebase is strictly separated into 5 core "Platform Modules". 

## 1. `runtime-core/`
Handles the immediate execution of requests.
- **Contains:** AI routing engine, fallback escalation logic, and the core fast-path API.
- **Constraint:** Must have ZERO dependency on observability or billing databases.

## 2. `governance-core/`
Enforces the rules of the system.
- **Contains:** Policy engine, provenance tracking, rollout state machines, and the PolicyPack marketplace client.

## 3. `ops-core/`
Keeps the system alive and transparent.
- **Contains:** Telemetry ingestion, drift detection, incident management, Game Day schedulers, and the Executive Summarizer.

## 4. `enterprise-core/`
Features required for B2B procurement and compliance.
- **Contains:** Multi-region federation, data residency enforcers, quota limits, and SSO/Auth Brokers.

## 5. `intelligence-core/`
The brain of the platform.
- **Contains:** Provider benchmarking, spend economics (ROI calculations), Copilot Diagnostics, and the Time Machine Debugger.

> **Architectural Rule:** Cross-module communication must only happen via the `ControlPlane` API or asynchronous event queues. Modules may not directly import each other's internal classes.
