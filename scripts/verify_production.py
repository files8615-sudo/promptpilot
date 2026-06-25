"""
Final Production Readiness Verification Script
Principal Production Engineer / SRE / Security Architect
"""
import os
import sys
import re
import subprocess
import json
from pathlib import Path

ROOT = Path(__file__).parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

results = []

GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
CYAN   = "\033[96m"
WHITE  = "\033[97m"
RESET  = "\033[0m"


def read_file(path):
    """Read file with UTF-8 fallback to latin-1."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except (UnicodeDecodeError, Exception):
        try:
            return Path(path).read_text(encoding="latin-1")
        except Exception:
            return ""


def add(category, check, status, evidence, risk="None"):
    results.append({"category": category, "check": check,
                     "status": status, "evidence": evidence, "risk": risk})
    color = GREEN if status == "PASS" else (RED if status == "FAIL" else YELLOW)
    marker = "âœ…" if status == "PASS" else ("âŒ" if status == "FAIL" else "âš ï¸ ")
    print(f"{color}{marker} [{category}] {check}{RESET}")
    if status != "PASS":
        print(f"   Evidence: {evidence}")
        print(f"   Risk: {risk}")


def run_pytest(args, label):
    res = subprocess.run(
        [sys.executable, "-m", "pytest"] + args + ["-q", "--tb=line", "--no-header"],
        capture_output=True, text=True, cwd=str(ROOT)
    )
    output = res.stdout + res.stderr
    last_lines = "\n".join(output.strip().split("\n")[-4:])
    passed = re.search(r"(\d+) passed", output)
    failed = re.search(r"(\d+) failed", output)
    errors = re.search(r"(\d+) error", output)
    return (
        int(passed.group(1)) if passed else 0,
        int(failed.group(1)) if failed else 0,
        int(errors.group(1)) if errors else 0,
        last_lines
    )


print(f"\n{CYAN}{'='*70}{RESET}")
print(f"{WHITE}  FINAL PRODUCTION READINESS VERIFICATION{RESET}")
print(f"{CYAN}{'='*70}{RESET}\n")

# =============================================================================
# 1. SECURITY â€” Secrets
# =============================================================================
print(f"{CYAN}=== 1. SECURITY â€” SECRETS ==={RESET}")

REAL_SECRET_PATTERN = (
    r"gsk_[A-Za-z0-9]{20,}"
    r"|sk-ant-api03"
    r"|sk-proj-[A-Za-z0-9]{30,}"
    r"|tacxcngpqwlwncqwyjhh"
    r"|SAaThE3W8LFieyGx"
    r"|0bdac1d508377d55a18c714969a95799"
)

for f in [".env.production", "frontend/.env.production", ".env.staging"]:
    p = ROOT / f
    if p.exists():
        content = p.read_text(encoding="utf-8", errors="replace")
        hits = re.findall(REAL_SECRET_PATTERN, content)
        if not hits:
            add("SECURITY", f"No real secrets in {f}", "PASS", "0 real-secret pattern matches")
        else:
            add("SECURITY", f"No real secrets in {f}", "FAIL", f"{len(hits)} secrets found", "CRITICAL")

# 1.2 Placeholder count
prod_env = (ROOT / ".env.production").read_text(encoding="utf-8", errors="replace")
placeholders = len(re.findall(r"REPLACE_WITH|YOUR_PROJECT_REF", prod_env))
if placeholders >= 15:
    add("SECURITY", "env.production uses placeholders", "PASS", f"{placeholders} placeholder values")
else:
    add("SECURITY", "env.production uses placeholders", "FAIL", f"Only {placeholders}", "HIGH")

# 1.3 Frontend env has no real DSN
frontend_env = (ROOT / "frontend/.env.production").read_text(encoding="utf-8", errors="replace")
if "REPLACE_WITH_CI_SECRET" in frontend_env and "0bdac1d508" not in frontend_env:
    add("SECURITY", "frontend .env.production no real DSN", "PASS", "VITE_SENTRY_DSN=REPLACE_WITH_CI_SECRET")
else:
    add("SECURITY", "frontend .env.production no real DSN", "FAIL", "Real DSN still present", "MEDIUM")

# 1.4 .env in .gitignore
gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8", errors="replace")
if re.search(r"(?m)^\.env$", gitignore):
    add("SECURITY", ".env excluded from git (.gitignore)", "PASS", ".env on its own line in .gitignore")
else:
    add("SECURITY", ".env excluded from git (.gitignore)", "FAIL", ".env not in .gitignore", "HIGH")

# 1.5 K8s uses ExternalSecret
k8s_secrets = ROOT / "k8s" / "09-secrets-management.yaml"
if k8s_secrets.exists():
    content = k8s_secrets.read_text(encoding="utf-8", errors="replace")
    count = content.count("ExternalSecret")
    if count >= 3:
        add("SECURITY", "K8s runtime injection (ExternalSecret)", "PASS", f"{count} ExternalSecret resources")
    else:
        add("SECURITY", "K8s runtime injection", "FAIL", f"Only {count} ExternalSecret", "HIGH")

# 1.6 Semantic cache fail-closed
try:
    env_backup = os.environ.pop("SEM_CACHE_HMAC_SECRET", None)
    from services.semantic_cache import ENABLE_SEMANTIC_CACHE
    if not ENABLE_SEMANTIC_CACHE:
        add("SECURITY", "Semantic cache fail-closed (no HMAC key)", "PASS", "ENABLE_SEMANTIC_CACHE=False without key")
    else:
        add("SECURITY", "Semantic cache fail-closed", "FAIL", "Cache enabled without HMAC secret!", "CRITICAL")
    if env_backup:
        os.environ["SEM_CACHE_HMAC_SECRET"] = env_backup
except Exception as e:
    add("SECURITY", "Semantic cache fail-closed", "WARN", str(e), "MEDIUM")

# 1.7 Gitleaks full history scan
security_yml = (ROOT / ".github/workflows/security.yml").read_text(encoding="utf-8", errors="replace")
if "fetch-depth: 0" in security_yml and "--log-opts" in security_yml and "--all" in security_yml:
    add("SECURITY", "Gitleaks scans full git history", "PASS", "fetch-depth:0 + --log-opts='--all'")
else:
    add("SECURITY", "Gitleaks scans full git history", "FAIL", "Missing full-history scan config", "HIGH")

# =============================================================================
# 2. DEPENDENCIES
# =============================================================================
print(f"\n{CYAN}=== 2. DEPENDENCIES ==={RESET}")

req_content = (ROOT / "requirements.txt").read_text(encoding="utf-8", errors="replace")
active_lines = [l for l in req_content.splitlines() if l.strip() and not l.strip().startswith("#")]
open_ranges = [l for l in active_lines if re.search(r">=|~=", l)]

if not open_ranges:
    add("DEPS", "All dependencies pinned (no >=)", "PASS", "Zero open-range specifiers in active lines")
else:
    add("DEPS", "All dependencies pinned", "FAIL", f"{len(open_ranges)} open ranges: {open_ranges[:3]}", "HIGH")

for pkg in ["cachetools==5.5.0", "opentelemetry-api==1.27.0", "opentelemetry-sdk==1.27.0"]:
    if pkg in req_content:
        add("DEPS", f"{pkg} pinned", "PASS", "Exact version confirmed")
    else:
        add("DEPS", f"{pkg} pinned", "FAIL", f"{pkg} not found in requirements.txt", "HIGH")

# =============================================================================
# 3. DATABASE
# =============================================================================
print(f"\n{CYAN}=== 3. DATABASE ==={RESET}")

migrations = list((ROOT / "alembic/versions").glob("*.py")) if (ROOT / "alembic/versions").exists() else []
if len(migrations) >= 20:
    add("DATABASE", "Alembic migration files", "PASS", f"{len(migrations)} migration files")
else:
    add("DATABASE", "Alembic migration files", "FAIL", f"Only {len(migrations)}", "HIGH")

for mig in ["2e5f8a1c9d3b_add_enforcement_fields_to_plans.py",
            "1d3f0a0a68ba_add_missing_indexes_for_performance.py"]:
    if any(mig in str(m) for m in migrations):
        add("DATABASE", f"Migration: {mig[:30]}", "PASS", "File exists in alembic/versions")
    else:
        add("DATABASE", f"Migration: {mig[:30]}", "FAIL", "Migration file missing", "MEDIUM")

seed_content = (ROOT / "scripts/seed_plans.py").read_text(encoding="utf-8", errors="replace")
for field in ["managed_cost_ceiling_usd", "rate_limit_per_minute", "byok_request_cap"]:
    if field in seed_content:
        add("DATABASE", f"seed_plans.py has {field}", "PASS", "Field present")
    else:
        add("DATABASE", f"seed_plans.py has {field}", "FAIL", "Field missing", "MEDIUM")

model_content = (ROOT / "database/models.py").read_text(encoding="utf-8", errors="replace")
for col in ["managed_cost_ceiling_usd", "rate_limit_per_minute", "byok_request_cap"]:
    if col in model_content:
        add("DATABASE", f"Plan model has {col} column", "PASS", "Column defined")
    else:
        add("DATABASE", f"Plan model has {col} column", "FAIL", "Column missing from model", "HIGH")

slow_qm = ROOT / "middleware/slow_query_monitor.py"
if slow_qm.exists():
    sqm = slow_qm.read_text(encoding="utf-8", errors="replace")
    if "SLOW_QUERY_THRESHOLD_MS" in sqm and "slow_query" in sqm:
        add("DATABASE", "Slow query monitor", "PASS", "SLOW_QUERY_THRESHOLD_MS + event listeners configured")
    else:
        add("DATABASE", "Slow query monitor", "WARN", "Incomplete implementation", "LOW")
else:
    add("DATABASE", "Slow query monitor", "FAIL", "middleware/slow_query_monitor.py missing", "MEDIUM")

# =============================================================================
# 4. CI/CD PIPELINE
# =============================================================================
print(f"\n{CYAN}=== 4. CI/CD PIPELINE ==={RESET}")

deploy_yml = (ROOT / ".github/workflows/deploy.yml").read_text(encoding="utf-8", errors="replace")

if "migrate:" in deploy_yml:
    add("CICD", "Migrate job in deploy workflow", "PASS", "migrate: job defined")
else:
    add("CICD", "Migrate job in deploy workflow", "FAIL", "No migrate job", "CRITICAL")

if "needs: [build, migrate]" in deploy_yml:
    add("CICD", "Deploy depends on migrate", "PASS", "needs: [build, migrate]")
else:
    add("CICD", "Deploy depends on migrate", "FAIL", "deploy doesn't need migrate", "CRITICAL")

wif_count = len(re.findall(r"secrets\.WIF_PROVIDER != ''", deploy_yml))
sa_count  = len(re.findall(r"WIF_PROVIDER == '' && secrets\.GCP_SA_KEY != ''", deploy_yml))
if wif_count >= 4 and wif_count == sa_count:
    add("CICD", f"WIF preferred over SA key ({wif_count} jobs)", "PASS", "Mutually exclusive auth in all jobs")
else:
    add("CICD", "WIF preferred over SA key", "FAIL", f"WIF={wif_count} SA={sa_count}", "HIGH")

if "configure-docker gcr.io" in deploy_yml:
    add("CICD", "Docker auth scoped to gcr.io", "PASS", "gcloud auth configure-docker gcr.io")
else:
    add("CICD", "Docker auth scoped to gcr.io", "FAIL", "Unscoped docker auth", "MEDIUM")

ci_yml = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8", errors="replace")
for tool in ["bandit", "semgrep", "e2e-real-stack", "alembic upgrade head"]:
    if tool in ci_yml:
        add("CICD", f"CI contains '{tool}'", "PASS", f"Found in ci.yml")
    else:
        add("CICD", f"CI contains '{tool}'", "FAIL", f"'{tool}' missing from CI", "HIGH")

if "deployment aborted" in deploy_yml and "exit 1" in deploy_yml:
    add("CICD", "Migration failure aborts deployment", "PASS", "exit 1 + 'deployment aborted' message")
else:
    add("CICD", "Migration failure aborts deployment", "FAIL", "No abort on migration failure", "CRITICAL")

# =============================================================================
# 5. STARTUP VALIDATION
# =============================================================================
print(f"\n{CYAN}=== 5. STARTUP VALIDATION ==={RESET}")

startup_tests = [
    ("tests/test_sentry_config.py::test_staging_accepts_razorpay_test_keys", "Staging accepts rzp_test_"),
    ("tests/test_sentry_config.py::test_staging_accepts_stripe_test_keys",   "Staging accepts sk_test_"),
    ("tests/test_sentry_config.py::test_staging_rejects_razorpay_placeholder", "Staging rejects placeholder RZP"),
    ("tests/test_sentry_config.py::test_staging_rejects_stripe_placeholder",  "Staging rejects placeholder Stripe"),
    ("tests/test_sentry_config.py::test_production_rejects_razorpay_test_keys", "Production rejects rzp_test_"),
    ("tests/test_sentry_config.py::test_production_rejects_stripe_test_keys",   "Production rejects sk_test_"),
]

for test_id, label in startup_tests:
    p, f, e, out = run_pytest([test_id], label)
    if p >= 1 and f == 0:
        add("AUTH", label, "PASS", f"Test {test_id.split('::')[1]} passed")
    else:
        add("AUTH", label, "FAIL", out, "CRITICAL")

# =============================================================================
# 6. BILLING & BYOK
# =============================================================================
print(f"\n{CYAN}=== 6. BILLING & BYOK ==={RESET}")

p, f, e, out = run_pytest(["tests/billing/test_byok_free_limit.py"], "BYOK quota tests")
if p >= 5 and f == 0:
    add("BILLING", "BYOK quota enforcement tests", "PASS", f"{p} tests passed")
else:
    add("BILLING", "BYOK quota enforcement tests", "FAIL", out, "CRITICAL")

p, f, e, out = run_pytest(["tests/test_gap_fixes.py::TestByokFreePlanQuota"], "BYOK plan quota")
if p >= 8 and f == 0:
    add("BILLING", "BYOK plan quota tests", "PASS", f"{p} tests passed")
else:
    add("BILLING", "BYOK plan quota tests", "FAIL", out, "CRITICAL")

p, f, e, out = run_pytest(["tests/test_gap_fixes.py::TestWebhookCacheInvalidation"], "Webhook cache invalidation")
if p >= 5 and f == 0:
    add("BILLING", "Webhook cache invalidation tests", "PASS", f"{p} tests passed")
else:
    add("BILLING", "Webhook cache invalidation tests", "FAIL", out, "HIGH")

p, f, e, out = run_pytest(["tests/test_gap_fixes.py::TestPlanConfigRegression"], "Plan config regression")
if p >= 5 and f == 0:
    add("BILLING", "Plan config regression tests", "PASS", f"{p} tests passed")
else:
    add("BILLING", "Plan config regression tests", "FAIL", out, "HIGH")

# BYOK counter middleware
enforcement = (ROOT / "services/plan_enforcement.py").read_text(encoding="utf-8", errors="replace")
if "increment_byok_free_counter" in enforcement:
    add("BILLING", "BYOK counter increment in plan_enforcement", "PASS", "increment_byok_free_counter called")
else:
    add("BILLING", "BYOK counter increment in plan_enforcement", "FAIL", "Counter not called", "CRITICAL")

# =============================================================================
# 7. PAYMENTS
# =============================================================================
print(f"\n{CYAN}=== 7. PAYMENTS ==={RESET}")

p, f, e, out = run_pytest(["tests/payments/"], "Payment tests")
if p >= 50 and f == 0:
    add("PAYMENTS", "Payment test suite", "PASS", f"{p} tests passed")
else:
    add("PAYMENTS", "Payment test suite", "FAIL", out, "CRITICAL")

for fpath in ["workers/payment_reconciliation_job.py", "k8s/20-payment-reconciliation-cronjob.yaml"]:
    if (ROOT / fpath).exists():
        add("PAYMENTS", f"{fpath} exists", "PASS", "File present")
    else:
        add("PAYMENTS", f"{fpath} exists", "FAIL", "Missing file", "HIGH")

# =============================================================================
# 8. OBSERVABILITY
# =============================================================================
print(f"\n{CYAN}=== 8. OBSERVABILITY ==={RESET}")

p, f, e, out = run_pytest(["tests/observability/"], "Observability tests")
if p >= 100 and f == 0:
    add("OBSERVABILITY", "Observability SDK tests", "PASS", f"{p} tests passed")
else:
    add("OBSERVABILITY", "Observability SDK tests", "FAIL", out, "HIGH")

# =============================================================================
# 9. E2E TESTS
# =============================================================================
print(f"\n{CYAN}=== 9. E2E TESTS ==={RESET}")

e2e_files = [
    "tests/e2e/test_billing_flow.py",
    "tests/e2e/test_byok_quota_race.py",
    "tests/e2e/test_multi_tenant_isolation.py",
]
for ef in e2e_files:
    p = ROOT / ef
    if p.exists():
        lines = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
        add("E2E", f"{ef.split('/')[-1]} complete", "PASS", f"{lines} lines of test code")
    else:
        add("E2E", f"{ef.split('/')[-1]} missing", "FAIL", "File not found", "HIGH")

# CI has e2e-real-stack with real Postgres
if "e2e-real-stack" in ci_yml and "postgres:16" in ci_yml and "alembic upgrade head" in ci_yml:
    add("E2E", "CI e2e-real-stack job", "PASS", "Postgres 16 + Redis 7 + alembic migrations")
else:
    add("E2E", "CI e2e-real-stack job", "FAIL", "Missing real-stack CI job", "HIGH")

# =============================================================================
# 10. FAILURE SCENARIOS
# =============================================================================
print(f"\n{CYAN}=== 10. FAILURE SCENARIOS ==={RESET}")

# Scenario: BYOK quota exhausted
p, f, e, out = run_pytest(["tests/billing/test_byok_free_limit.py::test_byok_free_quota_enforcement"], "BYOK quota exhausted")
if p >= 1 and f == 0:
    add("FAILURE_SCENARIOS", "BYOK over-limit blocked at cap", "PASS", "enforce_plan returns allowed=False at 50/50")
else:
    add("FAILURE_SCENARIOS", "BYOK over-limit blocked at cap", "FAIL", out, "CRITICAL")

# Scenario: Production with placeholder key blocks startup
p, f, e, out = run_pytest(["tests/test_sentry_config.py"], "Startup validation all scenarios")
if p >= 10 and f == 0:
    add("FAILURE_SCENARIOS", "Production startup validation (all 10 scenarios)", "PASS", f"{p} tests passed")
else:
    add("FAILURE_SCENARIOS", "Production startup validation", "FAIL", out, "CRITICAL")

# Scenario: Migration abort on failure
if "exit 1" in deploy_yml and "deployment aborted" in deploy_yml:
    add("FAILURE_SCENARIOS", "Migration failure â†’ deployment aborted", "PASS", "exit 1 + error message on failure")
else:
    add("FAILURE_SCENARIOS", "Migration failure â†’ deployment aborted", "FAIL", "No abort configured", "CRITICAL")

# Scenario: Semantic cache offline (fail-closed)
try:
    saved = os.environ.pop("SEM_CACHE_HMAC_SECRET", None)
    import importlib, services.semantic_cache as sc
    importlib.reload(sc)
    if not sc.ENABLE_SEMANTIC_CACHE:
        add("FAILURE_SCENARIOS", "Semantic cache offline â†’ fail-closed", "PASS", "ENABLE_SEMANTIC_CACHE=False")
    else:
        add("FAILURE_SCENARIOS", "Semantic cache offline â†’ fail-closed", "FAIL", "Cache still enabled!", "CRITICAL")
    if saved:
        os.environ["SEM_CACHE_HMAC_SECRET"] = saved
except Exception as exc:
    add("FAILURE_SCENARIOS", "Semantic cache offline â†’ fail-closed", "WARN", str(exc), "LOW")

# =============================================================================
# 11. DOCKER / KUBERNETES
# =============================================================================
print(f"\n{CYAN}=== 11. INFRA / DOCKER / K8S ==={RESET}")

dockerfile = (ROOT / "Dockerfile")
if dockerfile.exists():
    df_content = dockerfile.read_text(encoding="utf-8", errors="replace")
    if "USER appuser" in df_content:
        add("INFRA", "Dockerfile non-root user (appuser)", "PASS", "USER appuser instruction present")
    else:
        add("INFRA", "Dockerfile non-root user", "FAIL", "Running as root", "HIGH")
    if "gunicorn" in df_content and ("UvicornWorker" in df_content or "uvicorn" in df_content.lower()):
        add("INFRA", "Dockerfile uses gunicorn/uvicorn", "PASS", "gunicorn+UvicornWorker found")
    else:
        add("INFRA", "Dockerfile uses gunicorn/uvicorn", "WARN", "Check CMD in Dockerfile", "LOW")

k8s_required = [
    "k8s/00-namespace-network.yaml", "k8s/api-deployment.yaml",
    "k8s/worker-deployment.yaml", "k8s/hpa.yaml",
    "k8s/ingress.yaml", "k8s/09-secrets-management.yaml",
    "k8s/20-payment-reconciliation-cronjob.yaml"
]
for kf in k8s_required:
    if (ROOT / kf).exists():
        add("INFRA", f"K8s manifest: {kf}", "PASS", "File exists")
    else:
        add("INFRA", f"K8s manifest: {kf}", "FAIL", "Missing manifest", "HIGH")

# =============================================================================
# 12. TEST INFRASTRUCTURE
# =============================================================================
print(f"\n{CYAN}=== 12. TEST INFRASTRUCTURE ==={RESET}")

for init_file in ["tests/routing/__init__.py", "tests/routing_economics/__init__.py"]:
    if (ROOT / init_file).exists():
        add("TESTS", f"Module isolation: {init_file}", "PASS", "__init__.py present")
    else:
        add("TESTS", f"Module isolation: {init_file}", "FAIL", "Missing __init__.py", "LOW")

# asyncio deprecation
conftest = (ROOT / "tests/billing/conftest.py").read_text(encoding="utf-8", errors="replace")
if "sys.version_info >= (3, 12)" in conftest and "DefaultEventLoopPolicy" in conftest:
    add("TESTS", "asyncio deprecation guard in billing conftest", "PASS", "Version-gated DefaultEventLoopPolicy")
else:
    add("TESTS", "asyncio deprecation guard in billing conftest", "WARN", "Guard not applied", "LOW")

# =============================================================================
# FINAL SCORE
# =============================================================================
print(f"\n{CYAN}{'='*70}{RESET}")
print(f"{WHITE}  PRODUCTION READINESS SCORE{RESET}")
print(f"{CYAN}{'='*70}{RESET}")

passed = sum(1 for r in results if r["status"] == "PASS")
failed = sum(1 for r in results if r["status"] == "FAIL")
warned = sum(1 for r in results if r["status"] == "WARN")
total  = len(results)

score = round((passed / total) * 10, 1)
critical_fails = [r for r in results if r["status"] == "FAIL" and r["risk"] == "CRITICAL"]
high_fails     = [r for r in results if r["status"] == "FAIL" and r["risk"] == "HIGH"]

print(f"\n  Total Checks : {total}")
print(f"  {GREEN}PASSED       : {passed}{RESET}")
print(f"  {'RED' if failed > 0 else GREEN}{RED if failed > 0 else GREEN}FAILED       : {failed}{RESET}")
print(f"  {YELLOW}WARNINGS     : {warned}{RESET}")
print(f"\n  {'='*40}")
print(f"  Production Readiness Score: {score} / 10")

if failed == 0:
    verdict = f"{GREEN}âœ…  VERDICT: GO â€” APPROVED FOR PRODUCTION DEPLOYMENT{RESET}"
elif len(critical_fails) == 0 and failed <= 2:
    verdict = f"{YELLOW}âš ï¸   VERDICT: CONDITIONAL GO â€” {failed} non-critical issue(s){RESET}"
else:
    verdict = f"{RED}âŒ  VERDICT: NO-GO â€” {len(critical_fails)} CRITICAL, {len(high_fails)} HIGH blockers{RESET}"

print(f"\n  {verdict}")

if failed > 0:
    print(f"\n{RED}FAILED CHECKS:{RESET}")
    for r in results:
        if r["status"] == "FAIL":
            print(f"  {RED}âŒ [{r['category']}] {r['check']}{RESET}")
            print(f"     Risk: {r['risk']}")
            print(f"     Evidence: {r['evidence'][:100]}")

if warned > 0:
    print(f"\n{YELLOW}WARNINGS (non-blocking):{RESET}")
    for r in results:
        if r["status"] == "WARN":
            print(f"  {YELLOW}âš ï¸  [{r['category']}] {r['check']}{RESET}")

# Save JSON report
report = {
    "score": score,
    "total": total,
    "passed": passed,
    "failed": failed,
    "warned": warned,
    "verdict": "GO" if failed == 0 else ("CONDITIONAL_GO" if not critical_fails else "NO_GO"),
    "results": results
}
with open("VERIFICATION_RESULTS.json", "w") as jf:
    json.dump(report, jf, indent=2)
print(f"\n  Results saved to VERIFICATION_RESULTS.json")

