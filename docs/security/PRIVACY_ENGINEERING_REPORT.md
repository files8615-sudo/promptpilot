# Privacy Engineering & Data Protection Report

**Scope:** Enterprise Multi-Region AI SaaS Platform
**Frameworks:** GDPR, CCPA, SOC 2 Privacy Principles
**Date:** 2026-05-18

---

## 1. Data Inventory & Classification Map

| Data Category | Stored Attributes | Classification | Location |
| :--- | :--- | :--- | :--- |
| **Account Data** | User ID, Username, Email address | PII | PostgreSQL (`users`) |
| **Authentication**| Hashed Passwords, OAuth Tokens, JWTs | Secret | PostgreSQL (`users`), Redis Cache |
| **Financial Data**| `external_customer_id`, Stripe IDs | Sensitive PII | PostgreSQL (`subscriptions`) |
| **User Content** | `raw_prompt`, Context Notes, System Prompts | UGC (High Risk PII) | PostgreSQL (`prompt_analyses`), Redis Cache |
| **AI Telemetry** | Chatbot names, task types, latency | Operational | Prometheus, PostgreSQL |
| **Infrastructure**| LLM API Keys, Webhook Secrets, DB Passwords | Critical Secret | Vault / K8s Secrets |

---

## 2. Encryption Architecture

### Encryption in Transit
- **External Traffic:** All inbound API and frontend traffic strictly enforced over **TLS 1.3** and **WSS** (WebSocket Secure). HTTP downgrades are blocked via HSTS.
- **Internal Microservices:** mTLS (Mutual TLS) enforced via Service Mesh (e.g., Istio/Linkerd) between API pods, Redis, and PostgreSQL nodes.
- **3rd Party Integrations:** LLM Provider APIs (OpenAI, Groq, Anthropic) and Payment Gateways (Stripe) communicated exclusively over TLS 1.2+.

### Encryption at Rest
- **Database Volumes:** PostgreSQL and Redis persistent volumes encrypted at the block level using **AES-256** (e.g., AWS EBS encryption / GCP CMEK).
- **Column-Level Encryption (CLE):** Application-layer encryption for 3rd-party integration keys or external tokens using authenticated encryption (e.g., AES-GCM) before DB insertion.
- **Key Management:** Master keys managed via AWS KMS / HashiCorp Vault with automated annual rotation.

---

## 3. Data Flow Map (Sensitive Flows)

```mermaid
flowchart TD
    User([End User / Client]) -- "TLS 1.3 (HTTPS/WSS)" --> API[API Gateway]
    API -- "mTLS" --> Auth[Auth Service]
    API -- "mTLS" --> PromptEngine[Prompt Intelligence Engine]
    
    Auth -- "mTLS" --> DB[(PostgreSQL Primary)]
    PromptEngine -- "mTLS" --> Cache[(Redis L2 Cache)]
    PromptEngine -- "TLS 1.3" --> LLM[External LLM Providers]
    
    subgraph Data Stores (AES-256 Encrypted at Rest)
        DB
        Cache
    end
    
    subgraph Privacy Boundaries
        API
        Auth
        PromptEngine
    end
```

---

## 4. Privacy Controls Checklist

### ✅ Data Minimization & Obfuscation
- [ ] **Log Scrubbing:** Enforce PII scrubbing (emails, IPs, `raw_prompt` snippets) from all application logs before forwarding to Loki/Datadog.
- [ ] **Prompt Masking:** Optional feature to detect and mask PII (SSN, phone numbers, emails) in user prompts via local NLP models before transmitting to external LLMs.
- [ ] **Minimal Collection:** Do not collect physical addresses or phone numbers unless required for specific billing jurisdictions.

### ✅ Retention & Deletion Rules
- [ ] **Logs & Telemetry:** Hard delete after 30 days.
- [ ] **User Prompts / Caches:** Redis semantic cache keys expire via TTL (e.g., 7 days max). PostgreSQL analysis history retained indefinitely *unless* the user requests deletion or the account is closed.
- [ ] **Right to be Forgotten (GDPR Art. 17):** Implement a `/v2/users/me/delete` endpoint. Hard-delete user records, anonymize related `raw_prompt` data, and decouple `organization` relationships within 30 days.
- [ ] **Backups:** Database backups (WAL) automatically cycle off after 30 days.

### ✅ Access Restrictions & Zero Trust
- [ ] **Least Privilege:** Engineers do not have standing access to production PostgreSQL.
- [ ] **Break-Glass Access:** Production data access requires JIT (Just-In-Time) provisioning, MFA, and is logged to a WORM (Write-Once-Read-Many) audit trail.
- [ ] **Tenant Isolation (RLS):** All database queries for user content must include `WHERE tenant_id = X` to prevent cross-tenant data leakage.

### ✅ Breach Notification Procedure (GDPR/CCPA Aligned)
1. **Detection & Triage:** Security/SRE pages incident response team upon detection of anomaly (e.g., anomalous mass exfiltration alert).
2. **Containment:** Revoke impacted API keys; trigger platform fail-closed circuit breakers if active exploitation is observed.
3. **Investigation:** Query WORM audit logs to establish blast radius and identify affected PII/Tenants.
4. **DPO Notification:** Internal Data Protection Officer notified immediately.
5. **Regulatory Notification:** File breach report to the lead supervisory authority within **72 hours** (GDPR Article 33).
6. **Tenant Notification:** Email affected users outlining the data exposed, potential risks, and mitigation steps taken without undue delay.
