#!/usr/bin/env bash
# =============================================================================
# Frontend ↔ Backend Healthcheck Script
# Platform: PromptPilot Enterprise AI SaaS
# Usage: ./scripts/frontend_healthcheck.sh [API_BASE_URL]
# =============================================================================
set -euo pipefail

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
API_BASE="${1:-http://localhost:8000}"
FRONTEND_BASE="${FRONTEND_URL:-http://localhost:5173}"
WS_BASE="${WS_BASE_URL:-ws://localhost:8000}"
TIMEOUT=10
PASS=0
FAIL=0
WARN=0

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
GREEN="\033[0;32m"; RED="\033[0;31m"; YELLOW="\033[1;33m"; NC="\033[0m"; BOLD="\033[1m"

pass()  { echo -e "${GREEN}✅ PASS${NC}  $1"; ((PASS++)); }
fail()  { echo -e "${RED}❌ FAIL${NC}  $1"; ((FAIL++)); }
warn()  { echo -e "${YELLOW}⚠️  WARN${NC}  $1"; ((WARN++)); }
header(){ echo -e "\n${BOLD}=== $1 ===${NC}"; }

http_status() {
  curl -s -o /dev/null -w "%{http_code}" --max-time "$TIMEOUT" "$@" 2>/dev/null || echo "000"
}

http_headers() {
  curl -s -I --max-time "$TIMEOUT" "$@" 2>/dev/null || true
}

http_body() {
  curl -s --max-time "$TIMEOUT" "$@" 2>/dev/null || echo ""
}

# ---------------------------------------------------------------------------
# Section 1 — Environment Variable Audit
# ---------------------------------------------------------------------------
header "1. Environment Variable Audit"

check_env_file() {
  local env_file="$1"
  if [[ -f "$env_file" ]]; then
    pass "Env file exists: $env_file"
    while IFS= read -r line; do
      [[ "$line" =~ ^#.*$ || -z "$line" ]] && continue
      key="${line%%=*}"
      val="${line#*=}"
      if [[ -z "$val" ]]; then
        warn "Empty value: $key in $env_file"
      fi
    done < "$env_file"
  else
    warn "Env file not found: $env_file"
  fi
}

check_env_file "frontend/.env.local"
check_env_file "frontend/.env"
check_env_file ".env.local"
check_env_file ".env"

# Check critical VITE_ vars
VITE_ENV_FILE="${VITE_ENV_FILE:-frontend/.env.local}"
for var in VITE_API_BASE_URL VITE_WS_BASE_URL; do
  if grep -q "^${var}=" "$VITE_ENV_FILE" 2>/dev/null; then
    pass "Env var present: $var"
  else
    warn "Env var missing (will use default): $var"
  fi
done

# ---------------------------------------------------------------------------
# Section 2 — Backend Reachability
# ---------------------------------------------------------------------------
header "2. Backend Reachability"

status=$(http_status "${API_BASE}/health")
if [[ "$status" == "200" ]]; then
  pass "GET /health → 200"
else
  fail "GET /health → $status (expected 200)"
fi

status=$(http_status "${API_BASE}/ready")
if [[ "$status" =~ ^(200|204)$ ]]; then
  pass "GET /ready → $status"
else
  warn "GET /ready → $status (may not be implemented)"
fi

# ---------------------------------------------------------------------------
# Section 3 — CORS Validation
# ---------------------------------------------------------------------------
header "3. CORS Validation"

cors_test() {
  local origin="$1"
  local endpoint="${2:-/health}"
  local headers
  headers=$(curl -s -I --max-time "$TIMEOUT" \
    -H "Origin: $origin" \
    -H "Access-Control-Request-Method: GET" \
    "${API_BASE}${endpoint}" 2>/dev/null || true)

  if echo "$headers" | grep -qi "access-control-allow-origin"; then
    local allowed_origin
    allowed_origin=$(echo "$headers" | grep -i "access-control-allow-origin" | head -1 | awk '{print $2}' | tr -d '\r')
    pass "CORS allows origin: $origin (got: $allowed_origin)"
  else
    fail "CORS header missing for origin: $origin"
  fi
}

cors_test "http://localhost:5173"
cors_test "http://localhost:5174"
cors_test "http://localhost:3000"

# CORS on public billing endpoint
headers=$(curl -s -I --max-time "$TIMEOUT" \
  -H "Origin: http://localhost:5173" \
  "${API_BASE}/api/billing/plans" 2>/dev/null || true)
if echo "$headers" | grep -qi "access-control-allow-origin"; then
  pass "CORS allows /api/billing/plans"
else
  warn "CORS not confirmed on /api/billing/plans"
fi

# ---------------------------------------------------------------------------
# Section 4 — Public Endpoint Accessibility
# ---------------------------------------------------------------------------
header "4. Public Endpoint Accessibility (No Auth Required)"

check_public() {
  local path="$1"
  local expected="${2:-200}"
  local status
  status=$(http_status "${API_BASE}${path}")
  if [[ "$status" == "$expected" ]]; then
    pass "GET ${path} → ${status} (no auth)"
  else
    fail "GET ${path} → ${status} (expected ${expected}, no auth)"
  fi
}

check_public "/health"
check_public "/api/billing/plans"
check_public "/billing/plans"
check_public "/docs" "200"

# ---------------------------------------------------------------------------
# Section 5 — JWT-Protected Endpoint (Expect 401/403)
# ---------------------------------------------------------------------------
header "5. Protected Endpoint Auth Enforcement"

check_protected() {
  local path="$1"
  local status
  status=$(http_status "${API_BASE}${path}")
  if [[ "$status" =~ ^(401|403)$ ]]; then
    pass "GET ${path} → ${status} (auth correctly required)"
  elif [[ "$status" == "422" ]]; then
    pass "GET ${path} → 422 (validation error — auth layer reached)"
  else
    fail "GET ${path} → ${status} (expected 401/403 without token)"
  fi
}

check_protected "/api/wallet/balance"
check_protected "/api/orgs"
check_protected "/v2/jobs/analyze"

# ---------------------------------------------------------------------------
# Section 6 — WebSocket Connectivity
# ---------------------------------------------------------------------------
header "6. WebSocket Connectivity"

if command -v websocat &>/dev/null; then
  ws_response=$(timeout 3 websocat "${WS_BASE}/ws/events" 2>&1 || true)
  if echo "$ws_response" | grep -qiE "(close|error|unauthorized|4001|101)"; then
    pass "WebSocket endpoint reachable at ${WS_BASE}/ws/events"
  else
    warn "WebSocket endpoint response unclear: $ws_response"
  fi
else
  # Fallback: check HTTP upgrade
  status=$(curl -s -o /dev/null -w "%{http_code}" --max-time 3 \
    -H "Connection: Upgrade" -H "Upgrade: websocket" \
    -H "Sec-WebSocket-Version: 13" -H "Sec-WebSocket-Key: dGVzdA==" \
    "${API_BASE}/ws/events" 2>/dev/null || echo "000")
  if [[ "$status" =~ ^(101|400|401)$ ]]; then
    pass "WebSocket endpoint responds (HTTP $status) at /ws/events"
  else
    warn "websocat not installed; WS status: $status. Install: cargo install websocat"
  fi
fi

# ---------------------------------------------------------------------------
# Section 7 — Frontend Build Artifacts
# ---------------------------------------------------------------------------
header "7. Frontend Build Artifacts"

for f in frontend/src/config.js frontend/src/api.js frontend/src/App.jsx frontend/src/main.jsx; do
  if [[ -f "$f" ]]; then
    pass "Frontend file exists: $f"
  else
    warn "Frontend file missing: $f"
  fi
done

# Check for JWT injection in api.js
if [[ -f "frontend/src/api.js" ]]; then
  if grep -q "Authorization" frontend/src/api.js; then
    pass "JWT header injection found in api.js"
  else
    warn "JWT auto-injection missing from api.js (add resolveHeaders with Bearer token)"
  fi
fi

# Check Vite config
if [[ -f "frontend/vite.config.js" ]] || [[ -f "frontend/vite.config.ts" ]]; then
  pass "Vite config found"
  local_vite_config="${VITE_CONFIG:-frontend/vite.config.js}"
  if [[ -f "$local_vite_config" ]]; then
    if grep -q "rewrite" "$local_vite_config"; then
      warn "Vite proxy has rewrite rule — verify it does not strip /api prefix"
    else
      pass "Vite config: no problematic rewrite rules detected"
    fi
  fi
else
  warn "Vite config not found"
fi

# ---------------------------------------------------------------------------
# Section 8 — Retry Logic Check
# ---------------------------------------------------------------------------
header "8. Frontend Retry Logic"

if [[ -f "frontend/src/api.js" ]]; then
  if grep -qE "(retry|backoff|attempt)" frontend/src/api.js; then
    pass "Retry logic found in api.js"
  else
    warn "No retry logic detected in api.js — add exponential backoff for 5xx"
  fi
fi

# ---------------------------------------------------------------------------
# Section 9 — React Router Flags
# ---------------------------------------------------------------------------
header "9. React Router v7 Flags"

for f in frontend/src/App.jsx frontend/src/main.jsx frontend/src/router.jsx; do
  if [[ -f "$f" ]]; then
    if grep -q "v7_startTransition" "$f" 2>/dev/null; then
      pass "React Router v7 future flag found in $f"
    fi
  fi
done

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
echo ""
echo -e "${BOLD}============================================================${NC}"
echo -e "${BOLD} FRONTEND ↔ BACKEND HEALTHCHECK SUMMARY${NC}"
echo -e "${BOLD}============================================================${NC}"
echo -e " API Base:      ${API_BASE}"
echo -e " Frontend Base: ${FRONTEND_BASE}"
echo -e " WS Base:       ${WS_BASE}"
echo ""
echo -e " ${GREEN}PASS: $PASS${NC}  |  ${YELLOW}WARN: $WARN${NC}  |  ${RED}FAIL: $FAIL${NC}"
echo ""

if [[ $FAIL -eq 0 ]]; then
  echo -e "${GREEN}✅ Frontend ↔ Backend connectivity: HEALTHY${NC}"
  exit 0
else
  echo -e "${RED}❌ Frontend ↔ Backend connectivity: $FAIL FAILURES${NC}"
  exit 1
fi
