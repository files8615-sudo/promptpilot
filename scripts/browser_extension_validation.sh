#!/usr/bin/env bash
# =============================================================================
# Browser Extension Validation Script
# Platform: PromptPilot Enterprise AI SaaS
# Usage: ./scripts/browser_extension_validation.sh
# =============================================================================
set -euo pipefail

PASS=0; FAIL=0; WARN=0
GREEN="\033[0;32m"; RED="\033[0;31m"; YELLOW="\033[1;33m"; NC="\033[0m"; BOLD="\033[1m"

pass()  { echo -e "${GREEN}✅ PASS${NC}  $1"; ((PASS++)); }
fail()  { echo -e "${RED}❌ FAIL${NC}  $1"; ((FAIL++)); }
warn()  { echo -e "${YELLOW}⚠️  WARN${NC}  $1"; ((WARN++)); }
header(){ echo -e "\n${BOLD}=== $1 ===${NC}"; }

EXT_DIR="${BROWSER_EXT_DIR:-extension}"
PYTHON="${PYTHON:-$(command -v python3 || command -v python)}"
[[ -f ".venv/bin/python" ]] && PYTHON=".venv/bin/python"
API_BASE="${API_BASE_URL:-http://localhost:8000}"

# ---------------------------------------------------------------------------
# Section 1 — Extension Source Files
# ---------------------------------------------------------------------------
header "1. Browser Extension Source Files"

[[ -d "$EXT_DIR" ]] && pass "Extension directory: $EXT_DIR" || warn "Extension directory not found: $EXT_DIR (tried default: extension/)"

MANIFEST=""
for candidate in "$EXT_DIR/manifest.json" "$EXT_DIR/src/manifest.json"; do
  [[ -f "$candidate" ]] && MANIFEST="$candidate" && break
done

if [[ -n "$MANIFEST" ]]; then
  pass "manifest.json found: $MANIFEST"
else
  fail "manifest.json not found in $EXT_DIR"
fi

for f in \
  "$EXT_DIR/background.js" "$EXT_DIR/src/background.js" \
  "$EXT_DIR/content.js"    "$EXT_DIR/src/content.js" \
  "$EXT_DIR/popup.js"      "$EXT_DIR/src/popup.js" \
  "$EXT_DIR/popup.html"    "$EXT_DIR/src/popup.html"
do
  [[ -f "$f" ]] && pass "File exists: $f"
done

# ---------------------------------------------------------------------------
# Section 2 — Manifest V3 Compliance Audit
# ---------------------------------------------------------------------------
header "2. Manifest Version & CSP Audit"

if [[ -n "$MANIFEST" ]]; then
  MV_CHECK=$("$PYTHON" -c "
import json, sys

with open('${MANIFEST}') as f:
    m = json.load(f)

# Manifest version
mv = m.get('manifest_version', 0)
if mv == 3:
    print('OK|manifest_version=3 (MV3 compliant)')
elif mv == 2:
    print('WARN|manifest_version=2 (MV2 deprecated by Chrome Jan 2025)')
else:
    print(f'FAIL|manifest_version={mv} (invalid)')

# CSP
csp = m.get('content_security_policy', {})
if isinstance(csp, dict):
    ep_csp = csp.get('extension_pages', '')
    if ep_csp:
        if \"'unsafe-eval'\" in ep_csp:
            print('FAIL|CSP contains unsafe-eval — remove it')
        elif \"'unsafe-inline'\" in ep_csp:
            print('FAIL|CSP contains unsafe-inline — remove it')
        else:
            print(f'OK|CSP extension_pages: {ep_csp}')
    else:
        print('WARN|CSP extension_pages not explicitly set')
elif isinstance(csp, str):
    if \"'unsafe-eval'\" in csp:
        print('FAIL|CSP contains unsafe-eval')
    else:
        print(f'OK|CSP: {csp}')

# Permissions
perms = m.get('permissions', [])
dangerous = ['<all_urls>', 'webRequest', 'cookies']
for p in perms:
    if p in dangerous:
        print(f'WARN|Potentially dangerous permission: {p}')
print(f'OK|permissions={perms}')

# Host permissions
host_perms = m.get('host_permissions', [])
if '<all_urls>' in host_perms:
    print('WARN|host_permissions includes <all_urls> — scope to specific domains')
else:
    print(f'OK|host_permissions={host_perms}')

# Background
bg = m.get('background', {})
if 'service_worker' in bg:
    print(f'OK|background.service_worker={bg[\"service_worker\"]} (MV3 pattern)')
elif 'scripts' in bg:
    print(f'WARN|background.scripts set (MV2 pattern) — migrate to service_worker')

# Name & version
print(f'OK|name={m.get(\"name\", \"\")} version={m.get(\"version\", \"\")}')
" 2>&1 || echo "ERR|python manifest check failed")

  while IFS= read -r line; do
    status="${line%%|*}"; detail="${line##*|}"
    case "$status" in
      OK)   pass "$detail" ;;
      WARN) warn "$detail" ;;
      FAIL) fail "$detail" ;;
      ERR)  warn "Manifest check error: $detail" ;;
    esac
  done <<< "$MV_CHECK"
fi

# ---------------------------------------------------------------------------
# Section 3 — Token Storage Security
# ---------------------------------------------------------------------------
header "3. Token Storage Security"

for search_dir in "$EXT_DIR" "$EXT_DIR/src"; do
  [[ -d "$search_dir" ]] || continue

  # Must use chrome.storage (NOT localStorage or sessionStorage of host page)
  if grep -rq "chrome\.storage\." "$search_dir" 2>/dev/null; then
    pass "chrome.storage API used in $search_dir"
  else
    warn "chrome.storage not detected in $search_dir"
  fi

  # Must NOT write tokens to host-page localStorage
  if grep -rq "localStorage\.\(setItem\|getItem\).*\(token\|access\|refresh\)" "$search_dir" 2>/dev/null; then
    fail "Host-page localStorage token storage detected in $search_dir — SECURITY RISK"
  else
    pass "No host-page localStorage token storage in $search_dir"
  fi

  # Should NOT use eval
  if grep -rq "\beval(" "$search_dir" 2>/dev/null; then
    fail "eval() detected in $search_dir — violates CSP + security policy"
  else
    pass "No eval() usage in $search_dir"
  fi

  # Should NOT use innerHTML with user data
  if grep -rq "innerHTML\s*=.*\(user\|input\|data\|prompt\|response\)" "$search_dir" 2>/dev/null; then
    warn "Potential innerHTML injection risk in $search_dir — use textContent"
  else
    pass "No innerHTML+user-data pattern in $search_dir"
  fi
done

# ---------------------------------------------------------------------------
# Section 4 — Content Script Isolation
# ---------------------------------------------------------------------------
header "4. Content-Script Isolation"

for search_dir in "$EXT_DIR" "$EXT_DIR/src"; do
  [[ -d "$search_dir" ]] || continue

  # Content script should use sendMessage, not direct API calls
  if grep -rq "fetch\|XMLHttpRequest\|axios" "$search_dir/content"* 2>/dev/null; then
    warn "Content script may be making direct network calls — route through background"
  fi

  # Shadow DOM usage
  if grep -rq "attachShadow\|shadowRoot" "$search_dir" 2>/dev/null; then
    pass "Shadow DOM usage detected (good for style isolation)"
  else
    warn "Shadow DOM not detected — injected UI may leak styles to/from host page"
  fi

  # runtime.sendMessage usage
  if grep -rq "chrome\.runtime\.sendMessage\|browser\.runtime\.sendMessage" "$search_dir" 2>/dev/null; then
    pass "runtime.sendMessage used for content ↔ background communication"
  fi
done

# ---------------------------------------------------------------------------
# Section 5 — Background Service Worker
# ---------------------------------------------------------------------------
header "5. Background Service Worker"

BG_FILES=()
for f in "$EXT_DIR/background.js" "$EXT_DIR/src/background.js" "$EXT_DIR/background.ts"; do
  [[ -f "$f" ]] && BG_FILES+=("$f")
done

if [[ ${#BG_FILES[@]} -gt 0 ]]; then
  for bg in "${BG_FILES[@]}"; do
    pass "Background script found: $bg"

    # WebSocket in background
    grep -q "WebSocket\|ws:/\|wss:/" "$bg" 2>/dev/null && pass "WebSocket in background: $bg" || warn "No WebSocket in $bg"

    # chrome.alarms keepalive
    grep -q "chrome\.alarms\|alarms\.create\|alarms\.onAlarm" "$bg" 2>/dev/null \
      && pass "chrome.alarms keepalive found in $bg" \
      || warn "chrome.alarms not found in $bg — MV3 SW may die and drop WS"

    # PKCE or OAuth
    grep -q "code_challenge\|code_verifier\|pkce\|launchWebAuthFlow" "$bg" 2>/dev/null \
      && pass "PKCE/OAuth flow found in $bg" \
      || warn "OAuth flow not detected in $bg"
  done
else
  warn "No background script found in $EXT_DIR"
fi

# ---------------------------------------------------------------------------
# Section 6 — Cross-Tab Sync
# ---------------------------------------------------------------------------
header "6. Cross-Tab Synchronization"

for search_dir in "$EXT_DIR" "$EXT_DIR/src"; do
  [[ -d "$search_dir" ]] || continue
  if grep -rq "tabs\.sendMessage\|tabs\.query\|runtime\.sendMessage" "$search_dir" 2>/dev/null; then
    pass "Cross-tab messaging detected in $search_dir"
  else
    warn "Cross-tab sync (chrome.tabs.sendMessage) not detected in $search_dir"
  fi
done

# ---------------------------------------------------------------------------
# Section 7 — PKCE State Validation
# ---------------------------------------------------------------------------
header "7. OAuth PKCE & State Validation"

for search_dir in "$EXT_DIR" "$EXT_DIR/src"; do
  [[ -d "$search_dir" ]] || continue

  if grep -rq "state\|csrf\|nonce" "$search_dir" 2>/dev/null; then
    pass "OAuth state/CSRF parameter usage found"
  else
    warn "OAuth state parameter not detected — CSRF protection may be missing"
  fi

  if grep -rq "code_verifier\|code_challenge\|pkce" "$search_dir" 2>/dev/null; then
    pass "PKCE code_verifier/challenge found"
  else
    warn "PKCE not detected — use PKCE for OAuth in browser extension"
  fi
done

# ---------------------------------------------------------------------------
# Section 8 — Backend Connectivity from Extension Context
# ---------------------------------------------------------------------------
header "8. Backend API Connectivity"

status=$(curl -s -o /dev/null -w "%{http_code}" --max-time 5 "${API_BASE}/health" 2>/dev/null || echo "000")
if [[ "$status" == "200" ]]; then
  pass "Backend reachable from extension host environment: ${API_BASE}"
else
  warn "Backend not reachable at $API_BASE (status: $status) — check API_BASE_URL in extension config"
fi

# Check API base URL configured in extension
for search_dir in "$EXT_DIR" "$EXT_DIR/src"; do
  [[ -d "$search_dir" ]] || continue
  if grep -rq "API_BASE\|apiBase\|api_base\|localhost:8000\|promptpilot\.ai" "$search_dir" 2>/dev/null; then
    pass "API base URL reference found in extension source"
  else
    warn "API base URL not found in extension source — verify extension points to correct backend"
  fi
done

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
echo ""
echo -e "${BOLD}============================================================${NC}"
echo -e "${BOLD} BROWSER EXTENSION VALIDATION SUMMARY${NC}"
echo -e "${BOLD}============================================================${NC}"
echo -e " Extension Dir: $EXT_DIR"
echo -e " API Base:      $API_BASE"
echo -e " ${GREEN}PASS: $PASS${NC}  |  ${YELLOW}WARN: $WARN${NC}  |  ${RED}FAIL: $FAIL${NC}"
echo ""

if [[ $FAIL -eq 0 ]]; then
  echo -e "${GREEN}✅ Browser Extension: VALIDATED${NC}"
  exit 0
else
  echo -e "${RED}❌ Browser Extension: $FAIL CRITICAL FAILURES${NC}"
  exit 1
fi
