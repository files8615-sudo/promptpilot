# Compliance Evidence Report

**Generated:** 2026-06-13T13-29-22Z  
**Score:** 26/27

| Control ID | Framework | Title | Status | Detail | File |
|---|---|---|---|---|---|
| CC6.1-01 | SOC2/ISO27001 | RS256 enforced, no HS256 fallback | ❌ FAIL | HS256 found! | `auth.py` |
| CC6.1-02 | SOC2/ISO27001 | JWT algorithm whitelist set | ✅ PASS | Whitelist: "RS256", "ES256" | `auth.py` |
| CC6.1-03 | SOC2/ISO27001 | require_mfa dependency present | ✅ PASS | require_mfa() in dependencies.py | `dependencies.py` |
| CC6.1-04 | SOC2/ISO27001 | MFA on governance mutations | ✅ PASS | require_mfa in governance.py | `routers/governance.py` |
| CC6.1-05 | SOC2/ISO27001 | MFA on enterprise onboarding/roles | ✅ PASS | require_mfa in enterprise_ops_router.py | `routers/enterprise_ops/enterprise_ops_router.py` |
| CC6.1-06 | SOC2/ISO27001 | MFA on code-edit endpoints | ✅ PASS | require_mfa in secure_edit.py | `routers/secure_edit.py` |
| CC6.1-07 | SOC2/ISO27001 | Session revocation endpoint present | ✅ PASS | Revoke/logout in auth router | `routers/auth.py` |
| CC6.7-01 | SOC2/ISO27001 | RSA key generation script present | ✅ PASS | generate_rsa_keys.py found | `scripts/generate_rsa_keys.py` |
| CC6.7-02 | SOC2/ISO27001 | RSA key size >= 2048 | ✅ PASS | Sizes found: {'2048', '4096'} | `scripts/generate_rsa_keys.py` |
| CC6.7-03 | SOC2/ISO27001 | Secret rotation service implemented | ✅ PASS | services/secret_rotation.py found | `services/secret_rotation.py` |
| CC7-01 | SOC2/ISO27001 | Audit log router present | ✅ PASS | routers/audit.py found | `routers/audit.py` |
| CC7-02 | SOC2/ISO27001 | Immutable audit log model referenced | ✅ PASS | AuditLog/edit_audit_log in audit.py | `routers/audit.py` |
| CC7-03 | SOC2/ISO27001 | Prometheus cardinality fix (route-template grouping) | ✅ PASS | route_template grouping in observability/middleware.py | `observability/middleware.py` |
| CC7-04 | SOC2/ISO27001 | Zero-trust security event metrics | ✅ PASS | zero_trust_rejections_total counter in metrics.py | `metrics.py` |
| CC7-05 | SOC2/ISO27001 | Redis debug print() leakage removed | ✅ PASS | No DEBUG print with Redis URL in shared_state.py | `shared_state.py` |
| CC6-AC-01 | SOC2/ISO27001 | require_admin RBAC dependency | ✅ PASS | require_admin() in dependencies.py | `dependencies.py` |
| CC6-AC-02 | SOC2/ISO27001 | require_role factory implemented | ✅ PASS | require_role() in dependencies.py | `dependencies.py` |
| CC6-AC-03 | SOC2/ISO27001 | PostgreSQL RLS session isolation | ✅ PASS | SET LOCAL app.current_tenant applied per session | `dependencies.py` |
| CC6-AC-04 | SOC2/ISO27001 | Zero-trust middleware active | ✅ PASS | ZeroTrust middleware in api.py | `api.py` |
| CC8-01 | SOC2/ISO27001 | Secure code-edit workflow with audit trail | ✅ PASS | routers/secure_edit.py found | `routers/secure_edit.py` |
| CC8-02 | SOC2/ISO27001 | Deployment checklist documented | ✅ PASS | DEPLOYMENT_CHECKLIST.md present | `DEPLOYMENT_CHECKLIST.md` |
| CC7.3-01 | SOC2/ISO27001 | IR runbooks present | ✅ PASS | 7 runbook(s) in docs/runbooks/ | `docs/runbooks/` |
| CC7.3-02 | SOC2/ISO27001 | SRE automated recovery script | ✅ PASS | scripts/sre_recovery.py found | `scripts/sre_recovery.py` |
| CC9-01 | SOC2/ISO27001 | Backup/restore script present | ✅ PASS | scripts/backup-restore.sh found | `scripts/backup-restore.sh` |
| CC9-02 | SOC2/ISO27001 | WAL archiving script present | ✅ PASS | scripts/wal-archiver.sh found | `scripts/wal-archiver.sh` |
| VULN-01 | NIST-CSF | Red-team security audit report | ✅ PASS | RED_TEAM_AUDIT_REPORT.md found | `docs/security/RED_TEAM_AUDIT_REPORT.md` |
| VULN-02 | NIST-CSF | Privacy engineering (GDPR/CCPA) report | ✅ PASS | PRIVACY_ENGINEERING_REPORT.md found | `docs/security/PRIVACY_ENGINEERING_REPORT.md` |

## ❌ Failed Controls

- **CC6.1-01** — RS256 enforced, no HS256 fallback: HS256 found!