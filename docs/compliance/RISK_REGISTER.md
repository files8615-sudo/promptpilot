# Enterprise Risk Register

| Risk ID | Risk Description | Impact | Likelihood | Inherent Risk | Mitigation Strategy | Residual Risk | Owner | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **RSK-01** | Unauthorized access to production databases via compromised developer credentials. | High | Med | **High** | Enforce MFA, implement Zero-Trust SSO, remove persistent direct DB access, use just-in-time (JIT) DB auth. | **Low** | DevOps Lead | Active |
| **RSK-02** | Exposure of PII (Emails, Prompts) via centralized observability logs (Grafana Loki). | High | High | **Critical** | Deployed `pii_scrubber` in `logging_config.py` to strip emails and mask `raw_prompt` data before it leaves the app container. | **Low** | SecOps | Mitigated |
| **RSK-03** | Tenant data leakage resulting from insecure multi-tenant database queries. | High | Med | **High** | Deprecated session-based RLS. Enforced explicit `tenant_id` filtering at the ORM layer. | **Low** | Backend Lead | Mitigated |
| **RSK-04** | API unavailability due to LLM provider rate limits or timeouts. | Med | High | **High** | Deplemented Hybrid AI routing with Groq/OpenRouter fallback. Added circuit breakers and Redis caching. | **Low** | Architecture | Mitigated |
| **RSK-05** | Loss of platform availability due to single-point-of-failure in Redis. | High | Med | **High** | Partitioned Redis into specific roles (Cache, Queue, PubSub). Configured fallbacks to local memory. | **Low** | SRE Lead | Mitigated |
| **RSK-06** | Inability to comply with GDPR "Right to be Forgotten" requests within 30 days. | High | Low | **Med** | Implemented `DELETE /user/me/delete` for hard deletions and prompt anonymization. | **Low** | Privacy Eng | Mitigated |
| **RSK-07** | Supply chain attack via vulnerable third-party open-source dependencies. | High | Med | **High** | Integrate Dependabot/Snyk in CI pipeline to block vulnerable PRs. | **Med** | SecOps | Active |
