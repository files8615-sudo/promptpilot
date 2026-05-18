# Information Security Management System (ISMS) Control Framework

**Version:** 1.0
**Scope:** Enterprise AI Prompt Intelligence Platform

This framework maps the platform's internal security controls to the industry-standard frameworks: **ISO/IEC 27001:2022**, **NIST Cybersecurity Framework (CSF) v2.0**, and **AICPA SOC 2 (Trust Services Criteria - Security, Availability, Confidentiality, Privacy).**

## 1. Identify & Context (NIST: ID, ISO: Clause 4-6)
| Control Domain | Implementation | ISO 27001 | NIST CSF | SOC 2 TSC |
| :--- | :--- | :--- | :--- | :--- |
| **Asset Management** | All infra deployed via IaC (Terraform) and tracked in GitHub. Databases & Caches managed via managed services. | A.5.9 | ID.AM-1 | CC3.1 |
| **Risk Assessment** | Annual risk assessments and continuous threat modeling. Maintained in the `RISK_REGISTER.md`. | Clause 6.1.2 | ID.RA-1 | CC3.2 |
| **Data Classification** | PII and Sensitive Prompts mapped via `PRIVACY_ENGINEERING_REPORT.md` and scrubbed from observability logs. | A.5.12 | ID.AM-5 | C1.1, P1.1 |

## 2. Protect & Access (NIST: PR, ISO: Clause 7-8)
| Control Domain | Implementation | ISO 27001 | NIST CSF | SOC 2 TSC |
| :--- | :--- | :--- | :--- | :--- |
| **Identity & Access** | OAuth2/OIDC, PKCE, MFA for all platform access. RBAC strictly enforced. Zero-trust RLS in database. | A.5.15 | PR.AA-1 | CC6.1, CC6.2 |
| **Data Security** | AES-256 for at-rest storage. TLS 1.3/WSS for all transit. Redis payload encryption. | A.8.24 | PR.DS-1 | CC6.7 |
| **Tenant Isolation** | Explicit `tenant_id` filtering in all queries; logical separation in Postgres schemas. | A.5.14 | PR.DS-5 | CC6.6 |
| **Change Management** | Per-action approval workflows, mandatory CI/CD pipeline, PR reviews required for all code changes. | A.8.32 | PR.IP-3 | CC8.1 |

## 3. Detect & Monitor (NIST: DE, ISO: Clause 9)
| Control Domain | Implementation | ISO 27001 | NIST CSF | SOC 2 TSC |
| :--- | :--- | :--- | :--- | :--- |
| **Log Management** | Structured JSON logging (structlog) exporting to Grafana Loki. PII scrubbed prior to export. | A.8.15 | DE.CM-1 | CC7.2 |
| **Security Monitoring** | Real-time `security_events_total` metrics in Prometheus. Dashboards tracking 401s, 403s, and queue spikes. | A.8.16 | DE.CM-7 | CC7.3 |

## 4. Respond & Recover (NIST: RS/RC, ISO: Clause 10)
| Control Domain | Implementation | ISO 27001 | NIST CSF | SOC 2 TSC |
| :--- | :--- | :--- | :--- | :--- |
| **Incident Response** | Documented in `INCIDENT_RESPONSE_RUNBOOK.md`. PagerDuty escalation matrix for P1/P2 alerts. | A.5.24 | RS.MA-1 | CC7.4 |
| **Backup & DRP** | Read-replicas deployed for HA. Automated daily backups stored immutably for 30 days. | A.8.13 | RC.RP-1 | A1.2 |
