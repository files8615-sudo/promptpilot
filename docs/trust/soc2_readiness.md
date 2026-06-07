# SOC 2 Type II Readiness & Compliance Posture

This document outlines the Orchestrator's adherence to the AICPA Trust Services Criteria. It is designed to accelerate vendor security reviews and CISO audits.

## 1. Security
**Protection of system resources against unauthorized access.**
- **Tenant Isolation:** Multi-tenant logical isolation at the API gateway, database (Postgres RLS / tenant indexing), and messaging layers (Redis prefixes).
- **Access Control:** Single Sign-On (SAML 2.0 / OIDC) enforced for all administrator consoles. Role-Based Access Control (RBAC) restricts policy modifications to authorized personnel.
- **Infrastructure Security:** Cloud infrastructure provisioned exclusively via Infrastructure as Code (Terraform). Zero standing privileges (ZSP) for engineering staff; production access requires temporary, audited credential checkout.
- **Vulnerability Management:** Automated SAST/DAST scanning in CI/CD pipelines. Monthly internal penetration testing and annual third-party audits.

## 2. Availability
**Accessibility of the system for operation and use.**
- **Auto-Scaling Infrastructure:** Stateless API tier automatically scales via Kubernetes HPA across multiple availability zones.
- **Failover & Redundancy:** 
  - Automated LLM provider failover within <100ms.
  - Multi-AZ Redis clusters with automated Sentinel failover.
- **Disaster Recovery:** RPO of 5 minutes (Continuous WAL archiving for Postgres) and RTO of <1 hour for complete regional restoration. Immutable disaster recovery runbooks are maintained and drilled quarterly.

## 3. Confidentiality
**Protection of sensitive information.**
- **Zero-Retention PII Scrubbing:** All payloads processed by the routing engine pass through an in-memory regex-based PII scrubber. Sensitive data (SSNs, API keys, credit cards) is masked *before* telemetry extraction.
- **Encryption in Transit:** All traffic is secured via TLS 1.3 (HTTPS/WSS).
- **Encryption at Rest:** All persisted telemetry and configuration data is encrypted using AES-256 via managed Cloud KMS keys.
- **Data Residency:** Tenants may opt into specific data residency regions (e.g., EU-Central) during onboarding to ensure compliance with GDPR/Schrems II.
