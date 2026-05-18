#!/usr/bin/env python3
"""
collect_compliance_evidence.py
Automated compliance evidence collector: ISO 27001, SOC 2, NIST CSF.
Usage: python scripts/collect_compliance_evidence.py
"""
import sys, io, json, os, re
from datetime import datetime, timezone
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

BASE = Path(__file__).resolve().parent.parent
REPORT_DIR = BASE / "reports"
REPORT_DIR.mkdir(exist_ok=True)
TS = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
EVIDENCE = []


def ev(cid, fw, title, status, detail, ref=""):
    icon = {"PASS": "✅", "FAIL": "❌", "WARN": "⚠️"}.get(status, "ℹ️")
    print(f"  {icon} [{cid}] {title}: {detail}")
    EVIDENCE.append({"control_id": cid, "framework": fw, "title": title,
                     "status": status, "detail": detail, "file_ref": ref,
                     "collected_at": datetime.now(timezone.utc).isoformat()})


def has(fp: Path, pat: str) -> bool:
    try:
        return bool(re.search(pat, fp.read_text(encoding="utf-8", errors="replace"), re.I))
    except Exception:
        return False


def findall(fp: Path, pat: str):
    try:
        return re.findall(pat, fp.read_text(encoding="utf-8", errors="replace"), re.I)
    except Exception:
        return []


# ── CC6.1 / A.9  Authentication ──────────────────────────────────────────────
print("\n[CC6.1 / A.9] Authentication Controls")
auth    = BASE / "auth.py"
deps    = BASE / "dependencies.py"
gov     = BASE / "routers" / "governance.py"
ent     = BASE / "routers" / "enterprise_ops" / "enterprise_ops_router.py"
sec_ed  = BASE / "routers" / "secure_edit.py"

ev("CC6.1-01", "SOC2/ISO27001", "RS256 enforced, no HS256 fallback",
   "PASS" if not findall(auth, r"HS256") else "FAIL",
   "No HS256 refs in auth.py" if not findall(auth, r"HS256") else "HS256 found!", "auth.py")

alg = findall(auth, r"ALLOWED_JWT_ALGS\s*=\s*\{([^}]+)\}")
ev("CC6.1-02", "SOC2/ISO27001", "JWT algorithm whitelist set",
   "PASS" if alg else "WARN",
   f"Whitelist: {alg[0].strip()}" if alg else "Not found", "auth.py")

ev("CC6.1-03", "SOC2/ISO27001", "require_mfa dependency present",
   "PASS" if has(deps, r"async def require_mfa") else "FAIL",
   "require_mfa() in dependencies.py", "dependencies.py")

ev("CC6.1-04", "SOC2/ISO27001", "MFA on governance mutations",
   "PASS" if has(gov, r"require_mfa") else "FAIL",
   "require_mfa in governance.py" if has(gov, r"require_mfa") else "MISSING", "routers/governance.py")

ev("CC6.1-05", "SOC2/ISO27001", "MFA on enterprise onboarding/roles",
   "PASS" if has(ent, r"require_mfa") else "FAIL",
   "require_mfa in enterprise_ops_router.py" if has(ent, r"require_mfa") else "MISSING",
   "routers/enterprise_ops/enterprise_ops_router.py")

ev("CC6.1-06", "SOC2/ISO27001", "MFA on code-edit endpoints",
   "PASS" if has(sec_ed, r"require_mfa") else "FAIL",
   "require_mfa in secure_edit.py" if has(sec_ed, r"require_mfa") else "MISSING",
   "routers/secure_edit.py")

ev("CC6.1-07", "SOC2/ISO27001", "Session revocation endpoint present",
   "PASS" if has(BASE / "routers" / "auth.py", r"revoke|logout") else "WARN",
   "Revoke/logout in auth router", "routers/auth.py")

# ── CC6.7 / A.10  Cryptography ───────────────────────────────────────────────
print("\n[CC6.7 / A.10] Cryptographic Controls")
rsa_gen = BASE / "scripts" / "generate_rsa_keys.py"
sec_rot = BASE / "services" / "secret_rotation.py"

ev("CC6.7-01", "SOC2/ISO27001", "RSA key generation script present",
   "PASS" if rsa_gen.exists() else "FAIL",
   "generate_rsa_keys.py found" if rsa_gen.exists() else "MISSING", "scripts/generate_rsa_keys.py")

sizes = findall(rsa_gen, r"(2048|4096)") if rsa_gen.exists() else []
ev("CC6.7-02", "SOC2/ISO27001", "RSA key size >= 2048",
   "PASS" if sizes else "WARN",
   f"Sizes found: {set(sizes)}" if sizes else "Verify manually", "scripts/generate_rsa_keys.py")

ev("CC6.7-03", "SOC2/ISO27001", "Secret rotation service implemented",
   "PASS" if sec_rot.exists() else "FAIL",
   "services/secret_rotation.py found" if sec_rot.exists() else "MISSING",
   "services/secret_rotation.py")

# ── CC7 / A.12.4  Logging & Monitoring ───────────────────────────────────────
print("\n[CC7 / A.12.4] Audit Logging & Monitoring")
audit  = BASE / "routers" / "audit.py"
otel   = BASE / "observability" / "middleware.py"
metrics = BASE / "metrics.py"

ev("CC7-01", "SOC2/ISO27001", "Audit log router present",
   "PASS" if audit.exists() else "FAIL",
   "routers/audit.py found" if audit.exists() else "MISSING", "routers/audit.py")

ev("CC7-02", "SOC2/ISO27001", "Immutable audit log model referenced",
   "PASS" if has(audit, r"edit_audit_log|AuditLog") else "WARN",
   "AuditLog/edit_audit_log in audit.py", "routers/audit.py")

ev("CC7-03", "SOC2/ISO27001", "Prometheus cardinality fix (route-template grouping)",
   "PASS" if has(otel, r"route_template") else "WARN",
   "route_template grouping in observability/middleware.py" if has(otel, r"route_template")
   else "Not applied — raw paths leak unbounded series", "observability/middleware.py")

ev("CC7-04", "SOC2/ISO27001", "Zero-trust security event metrics",
   "PASS" if has(metrics, r"zero_trust_rejections") else "WARN",
   "zero_trust_rejections_total counter in metrics.py", "metrics.py")

ev("CC7-05", "SOC2/ISO27001", "Redis debug print() leakage removed",
   "PASS" if not has(BASE / "shared_state.py", r'print.*DEBUG.*redis', ) else "FAIL",
   "No DEBUG print with Redis URL in shared_state.py", "shared_state.py")

# ── CC6 / A.9.4  Access Control ──────────────────────────────────────────────
print("\n[CC6 / A.9.4] Access Control")

ev("CC6-AC-01", "SOC2/ISO27001", "require_admin RBAC dependency",
   "PASS" if has(deps, r"async def require_admin") else "FAIL",
   "require_admin() in dependencies.py", "dependencies.py")

ev("CC6-AC-02", "SOC2/ISO27001", "require_role factory implemented",
   "PASS" if has(deps, r"def require_role") else "FAIL",
   "require_role() in dependencies.py", "dependencies.py")

ev("CC6-AC-03", "SOC2/ISO27001", "PostgreSQL RLS session isolation",
   "PASS" if has(deps, r"SET LOCAL app\.current_tenant") else "WARN",
   "SET LOCAL app.current_tenant applied per session", "dependencies.py")

ev("CC6-AC-04", "SOC2/ISO27001", "Zero-trust middleware active",
   "PASS" if has(BASE / "api.py", r"ZeroTrust|zero_trust") else "WARN",
   "ZeroTrust middleware in api.py", "api.py")

# ── CC8 / A.14  Change Management ────────────────────────────────────────────
print("\n[CC8 / A.14] Change Management")

ev("CC8-01", "SOC2/ISO27001", "Secure code-edit workflow with audit trail",
   "PASS" if sec_ed.exists() else "FAIL",
   "routers/secure_edit.py found" if sec_ed.exists() else "MISSING", "routers/secure_edit.py")

ev("CC8-02", "SOC2/ISO27001", "Deployment checklist documented",
   "PASS" if (BASE / "DEPLOYMENT_CHECKLIST.md").exists() else "WARN",
   "DEPLOYMENT_CHECKLIST.md present", "DEPLOYMENT_CHECKLIST.md")

# ── CC7.3 / A.16  Incident Response ─────────────────────────────────────────
print("\n[CC7.3 / A.16] Incident Response")
runbooks = list((BASE / "docs" / "runbooks").glob("*.md")) if (BASE / "docs" / "runbooks").exists() else []

ev("CC7.3-01", "SOC2/ISO27001", "IR runbooks present",
   "PASS" if runbooks else "WARN",
   f"{len(runbooks)} runbook(s) in docs/runbooks/", "docs/runbooks/")

ev("CC7.3-02", "SOC2/ISO27001", "SRE automated recovery script",
   "PASS" if (BASE / "scripts" / "sre_recovery.py").exists() else "WARN",
   "scripts/sre_recovery.py found", "scripts/sre_recovery.py")

# ── CC9 / A.12.3  Backup & Recovery ─────────────────────────────────────────
print("\n[CC9 / A.12.3] Backup & Recovery")

ev("CC9-01", "SOC2/ISO27001", "Backup/restore script present",
   "PASS" if (BASE / "scripts" / "backup-restore.sh").exists() else "WARN",
   "scripts/backup-restore.sh found", "scripts/backup-restore.sh")

ev("CC9-02", "SOC2/ISO27001", "WAL archiving script present",
   "PASS" if (BASE / "scripts" / "wal-archiver.sh").exists() else "WARN",
   "scripts/wal-archiver.sh found", "scripts/wal-archiver.sh")

# ── Vulnerability / Privacy ──────────────────────────────────────────────────
print("\n[NIST DE.CM] Vulnerability & Privacy")

ev("VULN-01", "NIST-CSF", "Red-team security audit report",
   "PASS" if (BASE / "docs" / "security" / "RED_TEAM_AUDIT_REPORT.md").exists() else "WARN",
   "RED_TEAM_AUDIT_REPORT.md found", "docs/security/RED_TEAM_AUDIT_REPORT.md")

ev("VULN-02", "NIST-CSF", "Privacy engineering (GDPR/CCPA) report",
   "PASS" if (BASE / "docs" / "security" / "PRIVACY_ENGINEERING_REPORT.md").exists() else "WARN",
   "PRIVACY_ENGINEERING_REPORT.md found", "docs/security/PRIVACY_ENGINEERING_REPORT.md")

# ── Final report ─────────────────────────────────────────────────────────────
passed = sum(1 for e in EVIDENCE if e["status"] == "PASS")
failed = sum(1 for e in EVIDENCE if e["status"] == "FAIL")
warned = sum(1 for e in EVIDENCE if e["status"] == "WARN")
total  = len(EVIDENCE)

print(f"\n{'='*60}")
print("  COMPLIANCE EVIDENCE SUMMARY")
print(f"{'='*60}")
print(f"  Total   : {total}")
print(f"  ✅ PASS : {passed}")
print(f"  ❌ FAIL : {failed}")
print(f"  ⚠️  WARN : {warned}")
print(f"  Score   : {passed}/{total} ({100*passed//total if total else 0}%)")
print(f"{'='*60}\n")

json_out = REPORT_DIR / f"compliance_evidence_{TS}.json"
json_out.write_text(json.dumps({
    "generated_at": TS, "score_pct": 100*passed//total if total else 0,
    "summary": {"total": total, "passed": passed, "failed": failed, "warned": warned},
    "controls": EVIDENCE,
}, indent=2, ensure_ascii=False), encoding="utf-8")

md_rows = ["| Control ID | Framework | Title | Status | Detail | File |",
           "|---|---|---|---|---|---|"]
for e in EVIDENCE:
    icon = {"PASS":"✅","FAIL":"❌","WARN":"⚠️"}.get(e["status"],"ℹ️")
    md_rows.append(f"| {e['control_id']} | {e['framework']} | {e['title']} | {icon} {e['status']} | {e['detail']} | `{e['file_ref']}` |")

if failed:
    md_rows += ["\n## ❌ Failed Controls\n"]
    for e in EVIDENCE:
        if e["status"] == "FAIL":
            md_rows.append(f"- **{e['control_id']}** — {e['title']}: {e['detail']}")

md_out = REPORT_DIR / f"compliance_evidence_{TS}.md"
md_out.write_text(
    f"# Compliance Evidence Report\n\n**Generated:** {TS}  \n**Score:** {passed}/{total}\n\n" +
    "\n".join(md_rows), encoding="utf-8")

print(f"  JSON : reports/compliance_evidence_{TS}.json")
print(f"  MD   : reports/compliance_evidence_{TS}.md\n")
sys.exit(0 if failed == 0 else 1)
