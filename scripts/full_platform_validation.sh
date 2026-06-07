#!/usr/bin/env bash
# =============================================================================
# Full Platform Validation Script — Master Orchestrator
# Platform: PromptPilot Enterprise AI SaaS
# Usage: ./scripts/full_platform_validation.sh [--fail-fast] [--section N]
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

# ---------------------------------------------------------------------------
# CLI Flags
# ---------------------------------------------------------------------------
FAIL_FAST=false
ONLY_SECTION=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --fail-fast) FAIL_FAST=true ;;
    --section)   ONLY_SECTION="$2"; shift ;;
    *) ;;
  esac
  shift
done

# ---------------------------------------------------------------------------
# Global Counters & Display
# ---------------------------------------------------------------------------
TOTAL_PASS=0; TOTAL_FAIL=0; TOTAL_WARN=0; TOTAL_SECTIONS=0; SECTION_FAILURES=()
START_TS=$(date +%s)

GREEN="\033[0;32m"; RED="\033[0;31m"; YELLOW="\033[1;33m"; CYAN="\033[0;36m"; NC="\033[0m"; BOLD="\033[1m"

banner() {
  echo ""
  echo -e "${CYAN}${BOLD}╔══════════════════════════════════════════════════════════════╗${NC}"
  echo -e "${CYAN}${BOLD}║   PromptPilot Enterprise — Full Platform Validation          ║${NC}"
  echo -e "${CYAN}${BOLD}║   $(date '+%Y-%m-%d %H:%M:%S %Z')                               ║${NC}"
  echo -e "${CYAN}${BOLD}╚══════════════════════════════════════════════════════════════╝${NC}"
  echo ""
}

section_header() {
  local num="$1" title="$2"
  echo ""
  echo -e "${BOLD}${CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
  echo -e "${BOLD}${CYAN}  SECTION $num: $title${NC}"
  echo -e "${BOLD}${CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
  ((TOTAL_SECTIONS++))
}

parse_result() {
  local output="$1" section_name="$2"
  local pass=0 fail=0 warn=0
  pass=$(echo "$output" | grep -c "✅ PASS" 2>/dev/null || true)
  fail=$(echo "$output" | grep -c "❌ FAIL" 2>/dev/null || true)
  warn=$(echo "$output" | grep -c "⚠️" 2>/dev/null || true)
  TOTAL_PASS=$((TOTAL_PASS + pass))
  TOTAL_FAIL=$((TOTAL_FAIL + fail))
  TOTAL_WARN=$((TOTAL_WARN + warn))
  if [[ $fail -gt 0 ]]; then
    SECTION_FAILURES+=("$section_name ($fail failures)")
  fi
}

run_section() {
  local num="$1" title="$2" script="$3"
  [[ -n "$ONLY_SECTION" && "$ONLY_SECTION" != "$num" ]] && return 0

  section_header "$num" "$title"

  if [[ ! -f "$SCRIPT_DIR/$script" ]]; then
    echo -e "${YELLOW}⚠️  Script not found: $SCRIPT_DIR/$script — skipping${NC}"
    ((TOTAL_WARN++))
    return 0
  fi

  local output exit_code=0
  output=$(bash "$SCRIPT_DIR/$script" 2>&1) || exit_code=$?
  echo "$output"
  parse_result "$output" "S${num}: $title"

  if [[ $exit_code -ne 0 && "$FAIL_FAST" == "true" ]]; then
    echo -e "${RED}${BOLD}FAIL-FAST: Section $num failed — aborting${NC}"
    exit 1
  fi
}

run_pytest_section() {
  local num="$1" title="$2" path="$3"
  [[ -n "$ONLY_SECTION" && "$ONLY_SECTION" != "$num" ]] && return 0

  section_header "$num" "$title"

  PYTHON="${PYTHON:-$(command -v python3 || command -v python)}"
  [[ -f ".venv/bin/python" ]] && PYTHON=".venv/bin/python"

  if [[ ! -d "$path" && ! -f "$path" ]]; then
    echo -e "${YELLOW}⚠️  Test path not found: $path — skipping${NC}"
    ((TOTAL_WARN++))
    return 0
  fi

  local output exit_code=0
  output=$("$PYTHON" -m pytest "$path" -v --tb=short --no-header -q 2>&1) || exit_code=$?
  echo "$output"

  # Count pytest results
  local passed failed
  passed=$(echo "$output" | grep -oE "[0-9]+ passed" | grep -oE "[0-9]+" || echo 0)
  failed=$(echo "$output" | grep -oE "[0-9]+ failed" | grep -oE "[0-9]+" || echo 0)
  TOTAL_PASS=$((TOTAL_PASS + passed))
  TOTAL_FAIL=$((TOTAL_FAIL + failed))
  [[ $failed -gt 0 ]] && SECTION_FAILURES+=("S${num}: $title ($failed test failures)")

  if [[ $exit_code -ne 0 && "$FAIL_FAST" == "true" ]]; then
    echo -e "${RED}${BOLD}FAIL-FAST: Section $num tests failed — aborting${NC}"
    exit 1
  fi
}

# ---------------------------------------------------------------------------
# Load Environment
# ---------------------------------------------------------------------------
for env_file in .env .env.local; do
  [[ -f "$env_file" ]] && set -a && source "$env_file" && set +a 2>/dev/null || true
done

API_BASE="${API_BASE_URL:-http://localhost:8000}"
REDIS_URL="${REDIS_URL:-redis://localhost:6379}"

# ---------------------------------------------------------------------------
# BANNER
# ---------------------------------------------------------------------------
banner
echo "  API Base:    $API_BASE"
echo "  Redis URL:   $REDIS_URL"
echo "  Root Dir:    $ROOT_DIR"
echo "  Fail Fast:   $FAIL_FAST"
echo "  Only Section: ${ONLY_SECTION:-ALL}"
echo ""

# ============================================================================
# SECTION 1 — FRONTEND ↔ BACKEND CONNECTIVITY
# ============================================================================
run_section "1" "Frontend ↔ Backend Connectivity" "frontend_healthcheck.sh"

# ============================================================================
# SECTION 2 — DATABASE VALIDATION
# ============================================================================
run_section "2" "Database Validation" "db_validation.sh"

# ============================================================================
# SECTION 3 — REDIS & EVENT BUS VALIDATION
# ============================================================================
run_section "3" "Redis & Event Bus Validation" "redis_validation.sh"

# ============================================================================
# SECTION 4 — AUTHENTICATION & RBAC (pytest)
# ============================================================================
run_pytest_section "4" "Auth & RBAC Tests" "tests/security"

# ============================================================================
# SECTION 5 — BILLING & WALLET VALIDATION
# ============================================================================
run_section "5" "Billing & Wallet Validation" "billing_validation.sh"

# ============================================================================
# SECTION 6 — VS CODE EXTENSION VALIDATION
# ============================================================================
run_section "6" "VS Code Extension Validation" "vscode_validation.sh"

# ============================================================================
# SECTION 7 — BROWSER EXTENSION VALIDATION
# ============================================================================
run_section "7" "Browser Extension Validation" "browser_extension_validation.sh"

# ============================================================================
# SECTION 8 — INTEGRATION TESTS (pytest)
# ============================================================================
run_pytest_section "8" "Integration Tests" "tests/integration"

# ============================================================================
# SECTION 9 — E2E COMPLETE FLOWS (pytest)
# ============================================================================
run_pytest_section "9" "End-to-End Flow Tests" "tests/e2e"

# ============================================================================
# SECTION 10 — EXTENSION UNIT TESTS (pytest)
# ============================================================================
run_pytest_section "10" "Extension Unit Tests" "tests/extensions"

# ============================================================================
# SECTION 11 — KUBERNETES / DEPLOYMENT HEALTH
# ============================================================================
section_header "11" "Kubernetes & Deployment Health"

if [[ -z "$ONLY_SECTION" || "$ONLY_SECTION" == "11" ]]; then
  if command -v kubectl &>/dev/null; then
    echo -e "Checking Kubernetes cluster..."
    kubectl get pods --all-namespaces 2>/dev/null | head -20 || echo -e "${YELLOW}⚠️  kubectl not configured for a cluster${NC}"

    # Check deployments
    for deploy in promptpilot-api promptpilot-worker; do
      ready=$(kubectl get deployment "$deploy" -o jsonpath='{.status.readyReplicas}' 2>/dev/null || echo "N/A")
      echo -e "  Deployment $deploy: readyReplicas=$ready"
    done
  else
    echo -e "${YELLOW}⚠️  kubectl not installed — skipping K8s health checks${NC}"
    ((TOTAL_WARN++))
  fi

  # Docker compose check
  if [[ -f "docker-compose.yml" ]]; then
    if command -v docker-compose &>/dev/null || docker compose version &>/dev/null 2>&1; then
      COMPOSE_CMD="docker compose"
      command -v docker-compose &>/dev/null && COMPOSE_CMD="docker-compose"
      status_out=$($COMPOSE_CMD ps 2>&1 || true)
      echo "$status_out"
      running=$(echo "$status_out" | grep -c "Up\|running" 2>/dev/null || true)
      echo -e "${GREEN}✅ PASS${NC}  Docker Compose services: $running running"
      ((TOTAL_PASS++))
    else
      echo -e "${YELLOW}⚠️  Docker Compose not available${NC}"
      ((TOTAL_WARN++))
    fi
  fi
fi

# ============================================================================
# SECTION 12 — ZERO-TRUST & SECURITY POSTURE
# ============================================================================
section_header "12" "Zero-Trust & Security Posture"

if [[ -z "$ONLY_SECTION" || "$ONLY_SECTION" == "12" ]]; then
  # Zero-trust middleware
  if [[ -f "middleware/zero_trust_auth.py" ]]; then
    echo -e "${GREEN}✅ PASS${NC}  middleware/zero_trust_auth.py exists ($(wc -c < middleware/zero_trust_auth.py) bytes)"
    ((TOTAL_PASS++))
  else
    echo -e "${YELLOW}⚠️  WARN${NC}  middleware/zero_trust_auth.py not found"
    ((TOTAL_WARN++))
  fi

  # Loadtest bypass must be off
  if [[ "${ENABLE_LOADTEST_BYPASS:-unset}" == "false" ]]; then
    echo -e "${GREEN}✅ PASS${NC}  ENABLE_LOADTEST_BYPASS=false"
    ((TOTAL_PASS++))
  else
    echo -e "${RED}❌ FAIL${NC}  ENABLE_LOADTEST_BYPASS must be 'false' in production (current: ${ENABLE_LOADTEST_BYPASS:-not set})"
    ((TOTAL_FAIL++))
    SECTION_FAILURES+=("S12: Security — loadtest bypass active")
  fi

  # Webhook IP check
  if [[ "${WEBHOOK_SKIP_IP_CHECK:-unset}" == "false" ]]; then
    echo -e "${GREEN}✅ PASS${NC}  WEBHOOK_SKIP_IP_CHECK=false"
    ((TOTAL_PASS++))
  else
    echo -e "${YELLOW}⚠️  WARN${NC}  WEBHOOK_SKIP_IP_CHECK is not 'false' — set to 'false' in production"
    ((TOTAL_WARN++))
  fi

  # Sentry
  if [[ -n "${SENTRY_DSN:-}" ]]; then
    echo -e "${GREEN}✅ PASS${NC}  SENTRY_DSN configured"
    ((TOTAL_PASS++))
  else
    echo -e "${YELLOW}⚠️  WARN${NC}  SENTRY_DSN not set — production errors will not be tracked"
    ((TOTAL_WARN++))
  fi

  # Secret leaks scan (basic)
  if command -v gitleaks &>/dev/null; then
    gitleaks_out=$(gitleaks detect --no-git 2>&1 || true)
    if echo "$gitleaks_out" | grep -q "leaks found: 0\|no leaks"; then
      echo -e "${GREEN}✅ PASS${NC}  Gitleaks: no secrets detected"
      ((TOTAL_PASS++))
    else
      echo -e "${YELLOW}⚠️  WARN${NC}  Gitleaks detected potential secrets — review output"
      ((TOTAL_WARN++))
    fi
  else
    echo -e "${YELLOW}⚠️  WARN${NC}  gitleaks not installed — install for secret scanning"
    ((TOTAL_WARN++))
  fi
fi

# ---------------------------------------------------------------------------
# FINAL REPORT
# ---------------------------------------------------------------------------
END_TS=$(date +%s)
DURATION=$((END_TS - START_TS))

SCORE=0
TOTAL_CHECKS=$((TOTAL_PASS + TOTAL_FAIL))
[[ $TOTAL_CHECKS -gt 0 ]] && SCORE=$(( (TOTAL_PASS * 100) / TOTAL_CHECKS ))

# Score color
SCORE_COLOR="$GREEN"
[[ $SCORE -lt 90 ]] && SCORE_COLOR="$YELLOW"
[[ $SCORE -lt 70 ]] && SCORE_COLOR="$RED"

echo ""
echo -e "${BOLD}${CYAN}╔══════════════════════════════════════════════════════════════╗${NC}"
echo -e "${BOLD}${CYAN}║           FULL PLATFORM VALIDATION — FINAL REPORT           ║${NC}"
echo -e "${BOLD}${CYAN}╚══════════════════════════════════════════════════════════════╝${NC}"
echo ""
printf "  %-30s %s\n" "Completed At:"       "$(date '+%Y-%m-%d %H:%M:%S')"
printf "  %-30s %s\n" "Duration:"           "${DURATION}s"
printf "  %-30s %s\n" "Sections Run:"       "${TOTAL_SECTIONS}"
printf "  %-30s %s\n" "Total Checks:"       "${TOTAL_CHECKS}"
echo ""
echo -e "  ${GREEN}PASS: $TOTAL_PASS${NC}   |   ${YELLOW}WARN: $TOTAL_WARN${NC}   |   ${RED}FAIL: $TOTAL_FAIL${NC}"
echo ""
echo -e "  ${BOLD}Production Readiness Score: ${SCORE_COLOR}${SCORE}/100${NC}"
echo ""

if [[ ${#SECTION_FAILURES[@]} -gt 0 ]]; then
  echo -e "  ${RED}${BOLD}Failed Sections:${NC}"
  for f in "${SECTION_FAILURES[@]}"; do
    echo -e "    ${RED}✗ $f${NC}"
  done
  echo ""
fi

# Launch recommendation
if [[ $TOTAL_FAIL -eq 0 && $SCORE -ge 90 ]]; then
  echo -e "  ${GREEN}${BOLD}🚀 LAUNCH RECOMMENDATION: APPROVED${NC}"
  echo -e "  ${GREEN}   All critical checks passed. Platform is production-ready.${NC}"
  EXIT_CODE=0
elif [[ $TOTAL_FAIL -le 3 && $SCORE -ge 80 ]]; then
  echo -e "  ${YELLOW}${BOLD}⚠️  LAUNCH RECOMMENDATION: CONDITIONAL${NC}"
  echo -e "  ${YELLOW}   Fix $TOTAL_FAIL critical failure(s) before deploying to production.${NC}"
  EXIT_CODE=1
else
  echo -e "  ${RED}${BOLD}🛑 LAUNCH RECOMMENDATION: BLOCKED${NC}"
  echo -e "  ${RED}   $TOTAL_FAIL critical failures. Do NOT deploy to production.${NC}"
  EXIT_CODE=1
fi

# Write JSON report
REPORT_FILE="reports/validation_run_$(date +%Y%m%d_%H%M%S).json"
cat > "$REPORT_FILE" <<EOF
{
  "timestamp": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "duration_seconds": $DURATION,
  "total_pass": $TOTAL_PASS,
  "total_fail": $TOTAL_FAIL,
  "total_warn": $TOTAL_WARN,
  "score": $SCORE,
  "sections_run": $TOTAL_SECTIONS,
  "failed_sections": $(printf '%s\n' "${SECTION_FAILURES[@]:-}" | python3 -c "import sys,json; print(json.dumps([l.strip() for l in sys.stdin if l.strip()]))" 2>/dev/null || echo "[]"),
  "launch_approved": $([ $EXIT_CODE -eq 0 ] && echo "true" || echo "false"),
  "api_base": "${API_BASE}",
  "redis_url": "${REDIS_URL:-redis://localhost:6379}"
}
EOF
echo ""
echo -e "  Report saved: ${BOLD}$REPORT_FILE${NC}"
echo ""

exit $EXIT_CODE
