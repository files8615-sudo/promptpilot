# Engineering Backlog: High-Risk Remediation

**Priority Order:** Security Hardening (Remote Edit, Auth) > Infrastructure Resilience (Redis SPOF) > Observability > Privacy > Compliance

| Epic / Ticket ID | Story Description | Acceptance Criteria | Severity | Owner | Dependencies | Target Timeline |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **EPIC-SEC-01** | **Secure Code-Edit Workflow & RCE Prevention** | N/A | **CRITICAL** | **AppSec Lead** | None | **Sprint 1** |
| SEC-01-01 | Implement per-action user approval gating for file modifications. | 1. Any file edit triggers a UI prompt. <br> 2. Action halts until user clicks 'Approve'. | Critical | AppSec Lead | UI Components | Sprint 1 |
| SEC-01-02 | Build secure permission model & RBAC for tool execution. | 1. Least-privilege applied to agents. <br> 2. Read-only permissions by default. | Critical | AppSec Lead | SEC-01-01 | Sprint 1 |
| SEC-01-03 | Add audit logging and transaction rollback support. | 1. All tool calls logged to Grafana Loki. <br> 2. Snapshot taken before edits for 1-click rollback. | High | Backend Lead | SEC-01-01 | Sprint 1 |
| **EPIC-SEC-02** | **Auth Modernization & Token Leakage Prevention** | N/A | **CRITICAL** | **Identity Eng** | None | **Sprint 1** |
| SEC-02-01 | Migrate to OAuth2/OIDC + PKCE for frontend/backend. | 1. Legacy tokens removed. <br> 2. OIDC flow verified via Identity Provider. | Critical | Identity Eng | None | Sprint 1 |
| SEC-02-02 | Implement HTTP-only secure cookies for session storage. | 1. `LocalStorage` cleared of tokens. <br> 2. `Secure`, `HttpOnly`, `SameSite=Strict` flags set. | Critical | Frontend Lead | SEC-02-01 | Sprint 1 |
| SEC-02-03 | Establish token rotation and WSS/TLS 1.3 everywhere. | 1. Refresh tokens rotate on use. <br> 2. WebSockets upgraded to WSS strictly. | High | SecOps | SEC-02-01 | Sprint 1 |
| **EPIC-INFRA-01** | **Redis HA & Infrastructure Resilience (SPOF)** | N/A | **HIGH** | **SRE Lead** | None | **Sprint 2** |
| INFRA-01-01 | Partition Redis into dedicated roles (Cache, Queue, PubSub). | 1. 3 distinct Redis instances deployed. <br> 2. Connection pools isolated per service. | High | SRE Lead | None | Sprint 2 |
| INFRA-01-02 | Implement "Fail-Open" in-memory fallback for Cache. | 1. If Cache Redis goes down, app falls back to local memory without crashing. | High | Backend Eng | INFRA-01-01 | Sprint 2 |
| INFRA-01-03 | Deploy Database Read-Replicas for analytics routing. | 1. Write queries hit Master. <br> 2. Analytical reads hit Replica via `AsyncReadSessionLocal`. | High | SRE Lead | None | Sprint 2 |
| **EPIC-OBS-01** | **Centralized Observability & Telemetry** | N/A | **MEDIUM** | **Platform Eng** | INFRA-01 | **Sprint 2** |
| OBS-01-01 | Implement structlog JSON logging & OpenTelemetry. | 1. All Python logs formatted as JSON. <br> 2. Traces span FastAPI, LLMs, and Redis. | Medium | Platform Eng | None | Sprint 2 |
| OBS-01-02 | Build Grafana dashboards for RED metrics & Queue Depth. | 1. Dashboards track Latency, Error Spikes, Auth Failures, and Queue Waits. | Medium | Platform Eng | OBS-01-01 | Sprint 2 |
| **EPIC-PRIV-01** | **Privacy Engineering & Data Minimization** | N/A | **MEDIUM** | **Privacy Eng** | OBS-01-01 | **Sprint 3** |
| PRIV-01-01 | Deploy PII Scrubber in logging pipeline. | 1. Emails & SSNs regex-masked. <br> 2. `raw_prompt` content scrubbed from observability logs. | High | Privacy Eng | OBS-01-01 | Sprint 3 |
| PRIV-01-02 | Build GDPR "Right to be Forgotten" endpoint. | 1. `DELETE /user/me/delete` hard deletes user. <br> 2. UGC (prompts/feedback) anonymized. | High | Backend Eng | None | Sprint 3 |
| PRIV-01-03 | Implement LLM Prompt Masking buffer. | 1. `services/privacy.py` intercepts prompts. <br> 2. Sensitive identifiers redacted before external API call. | Medium | Privacy Eng | None | Sprint 3 |
| **EPIC-COMP-01** | **ISMS Framework & Compliance Readiness** | N/A | **MEDIUM** | **GRC Lead** | All Epics | **Sprint 3** |
| COMP-01-01 | Baseline ISO 27001 / SOC 2 Control Matrix & Evidence Plan. | 1. Control Matrix documented. <br> 2. Evidence mapped for upcoming audits. | Medium | GRC Lead | None | Sprint 3 |
| COMP-01-02 | Formalize Enterprise IT Policies & Runbooks. | 1. Access, Change Management, Backup policies approved. <br> 2. PagerDuty runbook active. | Medium | GRC Lead | None | Sprint 3 |
