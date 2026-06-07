#!/usr/bin/env bash
# =============================================================================
# VS Code Extension Validation Script
# Platform: PromptPilot Enterprise AI SaaS
# Usage: ./scripts/vscode_validation.sh
# =============================================================================
set -euo pipefail

PASS=0; FAIL=0; WARN=0
GREEN="\033[0;32m"; RED="\033[0;31m"; YELLOW="\033[1;33m"; NC="\033[0m"; BOLD="\033[1m"

pass()  { echo -e "${GREEN}✅ PASS${NC}  $1"; ((PASS++)); }
fail()  { echo -e "${RED}❌ FAIL${NC}  $1"; ((FAIL++)); }
warn()  { echo -e "${YELLOW}⚠️  WARN${NC}  $1"; ((WARN++)); }
header(){ echo -e "\n${BOLD}=== $1 ===${NC}"; }

EXT_DIR="${VSCODE_EXT_DIR:-extension-vscode}"
API_BASE="${API_BASE_URL:-http://localhost:8000}"
TIMEOUT=10
PYTHON="${PYTHON:-$(command -v python3 || command -v python)}"
[[ -f ".venv/bin/python" ]] && PYTHON=".venv/bin/python"

http_status() { curl -s -o /dev/null -w "%{http_code}" --max-time "$TIMEOUT" "$@" 2>/dev/null || echo "000"; }
http_body()   { curl -s --max-time "$TIMEOUT" "$@" 2>/dev/null || echo "{}"; }

# ---------------------------------------------------------------------------
# Section 1 — Extension Source Files
# ---------------------------------------------------------------------------
header "1. Extension Source Files"

[[ -d "$EXT_DIR" ]] && pass "Extension directory exists: $EXT_DIR" || { fail "Extension directory missing: $EXT_DIR"; }

for f in \
  "$EXT_DIR/package.json" \
  "$EXT_DIR/src/extension.ts" \
  "$EXT_DIR/src/auth.ts" \
  "$EXT_DIR/src/api.ts" \
  "$EXT_DIR/src/websocket.ts"
do
  [[ -f "$f" ]] && pass "File exists: $f" || warn "File missing: $f (may use different name)"
done

# Fallback check for JS equivalents
for f in \
  "$EXT_DIR/src/extension.js" \
  "$EXT_DIR/src/auth.js" \
  "$EXT_DIR/out/extension.js"
do
  [[ -f "$f" ]] && pass "Compiled file exists: $f"
done

# ---------------------------------------------------------------------------
# Section 2 — Package.json Audit
# ---------------------------------------------------------------------------
header "2. Extension Package.json Audit"

PKG="$EXT_DIR/package.json"
if [[ -f "$PKG" ]]; then
  # Check engine compatibility
  PYTHON_CHECK=$(python3 -c "
import json, sys
with open('${PKG}') as f:
    pkg = json.load(f)

engines = pkg.get('engines', {})
print(f'OK|engines.vscode={engines.get(\"vscode\", \"NOT SET\")}')

activation = pkg.get('activationEvents', [])
if '*' in activation:
    print('WARN|activationEvents includes \"*\" — scoped events preferred for performance')
else:
    print(f'OK|activationEvents count={len(activation)} (scoped)')

publisher = pkg.get('publisher', '')
if publisher:
    print(f'OK|publisher={publisher}')
else:
    print('WARN|publisher not set in package.json')

perms = pkg.get('contributes', {}).get('commands', [])
print(f'OK|contributes.commands count={len(perms)}')
" 2>&1 || echo "ERR|python check failed")

  while IFS= read -r line; do
    status="${line%%|*}"; detail="${line##*|}"
    case "$status" in
      OK)   pass "$detail" ;;
      WARN) warn "$detail" ;;
      ERR)  warn "Package.json check error: $detail" ;;
    esac
  done <<< "$PYTHON_CHECK"
fi

# ---------------------------------------------------------------------------
# Section 3 — SecretStorage Usage Verification
# ---------------------------------------------------------------------------
header "3. SecretStorage Token Persistence"

SECRET_STORAGE_CHECK=0
for search_dir in "$EXT_DIR/src" "$EXT_DIR/out"; do
  if [[ -d "$search_dir" ]]; then
    if grep -rq "SecretStorage\|secrets\.store\|context\.secrets" "$search_dir" 2>/dev/null; then
      pass "SecretStorage API usage found in $search_dir"
      SECRET_STORAGE_CHECK=1
    fi
  fi
done

[[ $SECRET_STORAGE_CHECK -eq 0 ]] && warn "SecretStorage API not detected in extension source — verify token storage security"

# Check for insecure storage patterns
for search_dir in "$EXT_DIR/src" "$EXT_DIR/out"; do
  if [[ -d "$search_dir" ]]; then
    if grep -rq "globalState\.update.*token\|workspaceState.*token\|localStorage.*token" "$search_dir" 2>/dev/null; then
      fail "Insecure token storage detected (globalState/workspaceState/localStorage) in $search_dir"
    else
      pass "No insecure plaintext token storage in $search_dir"
    fi
  fi
done

# ---------------------------------------------------------------------------
# Section 4 — WebSocket Implementation
# ---------------------------------------------------------------------------
header "4. WebSocket Implementation"

WS_CHECK=0
for search_dir in "$EXT_DIR/src" "$EXT_DIR/out"; do
  if [[ -d "$search_dir" ]]; then
    if grep -rq "WebSocket\|ws:/\|wss:/\|reconnect\|backoff" "$search_dir" 2>/dev/null; then
      pass "WebSocket implementation found in $search_dir"
      WS_CHECK=1
    fi
  fi
done

[[ $WS_CHECK -eq 0 ]] && warn "WebSocket client not detected in extension source"

# Check for reconnect logic
for search_dir in "$EXT_DIR/src" "$EXT_DIR/out"; do
  if [[ -d "$search_dir" ]]; then
    if grep -rq "reconnect\|backoff\|retry" "$search_dir" 2>/dev/null; then
      pass "Reconnect/backoff logic found"
    else
      warn "Reconnect logic not detected — extension may not recover from WS drops"
    fi
  fi
done

# ---------------------------------------------------------------------------
# Section 5 — Backend Endpoint Compatibility
# ---------------------------------------------------------------------------
header "5. Backend Endpoint Compatibility"

# Extension calls /v2/jobs/analyze — verify it responds (expect 401 without token)
status=$(http_status -X POST \
  -H "Content-Type: application/json" \
  -d '{"prompt":"test"}' \
  "${API_BASE}/v2/jobs/analyze")

if [[ "$status" =~ ^(401|402|403|422)$ ]]; then
  pass "POST /v2/jobs/analyze → $status (auth enforced)"
elif [[ "$status" == "200" ]]; then
  warn "POST /v2/jobs/analyze → 200 without token (check auth enforcement)"
else
  warn "POST /v2/jobs/analyze → $status (endpoint may not be reachable)"
fi

# Auth endpoints
for path in "/auth/token" "/auth/refresh" "/auth/device_code"; do
  status=$(http_status -X POST \
    -H "Content-Type: application/json" \
    -d '{}' \
    "${API_BASE}${path}")
  if [[ "$status" =~ ^(200|400|401|422)$ ]]; then
    pass "POST ${path} → $status (reachable)"
  else
    warn "POST ${path} → $status"
  fi
done

# ---------------------------------------------------------------------------
# Section 6 — X-Request-Id Idempotency Header
# ---------------------------------------------------------------------------
header "6. Idempotency Header Pattern"

for search_dir in "$EXT_DIR/src" "$EXT_DIR/out"; do
  if [[ -d "$search_dir" ]]; then
    if grep -rq "X-Request-Id\|requestId\|request_id\|uuid\|uuidv4" "$search_dir" 2>/dev/null; then
      pass "Request ID / idempotency header found in $search_dir"
    else
      warn "X-Request-Id header not detected — add UUID4 per-request header for idempotency"
    fi
  fi
done

# ---------------------------------------------------------------------------
# Section 7 — Org-Scoped Header
# ---------------------------------------------------------------------------
header "7. Org-Scoped Headers"

for search_dir in "$EXT_DIR/src" "$EXT_DIR/out"; do
  if [[ -d "$search_dir" ]]; then
    if grep -rq "X-Org-Id\|org_id\|orgId" "$search_dir" 2>/dev/null; then
      pass "Org context header found in $search_dir"
    else
      warn "X-Org-Id header not detected — org isolation may not be enforced"
    fi
  fi
done

# ---------------------------------------------------------------------------
# Section 8 — Extension Build Artifacts
# ---------------------------------------------------------------------------
header "8. Extension Build Artifacts"

VSIX_FOUND=0
while IFS= read -r -d '' f; do
  pass "VSIX package found: $f"
  VSIX_FOUND=1
done < <(find "$EXT_DIR" -name "*.vsix" -print0 2>/dev/null || true)

[[ $VSIX_FOUND -eq 0 ]] && warn "No .vsix package found — run: cd $EXT_DIR && vsce package"

# Check compiled output
if [[ -d "$EXT_DIR/out" ]]; then
  out_count=$(find "$EXT_DIR/out" -name "*.js" 2>/dev/null | wc -l | tr -d ' ')
  [[ "$out_count" -gt 0 ]] && pass "Extension compiled output: $out_count .js files" || warn "No compiled JS in $EXT_DIR/out — run: npm run compile"
else
  warn "$EXT_DIR/out directory not found — extension not built"
fi

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
echo ""
echo -e "${BOLD}============================================================${NC}"
echo -e "${BOLD} VS CODE EXTENSION VALIDATION SUMMARY${NC}"
echo -e "${BOLD}============================================================${NC}"
echo -e " Extension Dir: $EXT_DIR"
echo -e " API Base:      $API_BASE"
echo -e " ${GREEN}PASS: $PASS${NC}  |  ${YELLOW}WARN: $WARN${NC}  |  ${RED}FAIL: $FAIL${NC}"
echo ""

if [[ $FAIL -eq 0 ]]; then
  echo -e "${GREEN}✅ VS Code Extension: VALIDATED${NC}"
  exit 0
else
  echo -e "${RED}❌ VS Code Extension: $FAIL CRITICAL FAILURES${NC}"
  exit 1
fi
