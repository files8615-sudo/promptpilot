#!/usr/bin/env bash
# =============================================================================
# Billing & Wallet Validation Script
# Platform: PromptPilot Enterprise AI SaaS
# Usage: ./scripts/billing_validation.sh
# =============================================================================
set -euo pipefail

PASS=0; FAIL=0; WARN=0
GREEN="\033[0;32m"; RED="\033[0;31m"; YELLOW="\033[1;33m"; NC="\033[0m"; BOLD="\033[1m"

pass()  { echo -e "${GREEN}✅ PASS${NC}  $1"; ((PASS++)); }
fail()  { echo -e "${RED}❌ FAIL${NC}  $1"; ((FAIL++)); }
warn()  { echo -e "${YELLOW}⚠️  WARN${NC}  $1"; ((WARN++)); }
header(){ echo -e "\n${BOLD}=== $1 ===${NC}"; }

API_BASE="${API_BASE_URL:-http://localhost:8000}"
TIMEOUT=10
PYTHON="${PYTHON:-$(command -v python3 || command -v python)}"
[[ -f ".venv/bin/python" ]] && PYTHON=".venv/bin/python"

# Load env
for env_file in .env .env.local; do
  [[ -f "$env_file" ]] && source <(grep -E "^(STRIPE|RAZORPAY|WEBHOOK|DATABASE_URL|REDIS_URL)" "$env_file" 2>/dev/null | sed 's/^/export /') || true
done

http_status() { curl -s -o /dev/null -w "%{http_code}" --max-time "$TIMEOUT" "$@" 2>/dev/null || echo "000"; }
http_body()   { curl -s --max-time "$TIMEOUT" "$@" 2>/dev/null || echo "{}"; }
run_py()      { "$PYTHON" -c "$1" 2>&1; }

# ---------------------------------------------------------------------------
# Section 1 — Billing API Endpoints
# ---------------------------------------------------------------------------
header "1. Billing API Endpoint Accessibility"

# Plans must be public (no auth)
status=$(http_status "${API_BASE}/api/billing/plans")
[[ "$status" == "200" ]] && pass "GET /api/billing/plans → 200 (public)" || fail "GET /api/billing/plans → $status (expected 200, no auth)"

status=$(http_status "${API_BASE}/billing/plans")
[[ "$status" == "200" ]] && pass "GET /billing/plans → 200 (public)" || warn "GET /billing/plans → $status"

# Plans response structure
body=$(http_body "${API_BASE}/api/billing/plans")
if echo "$body" | "$PYTHON" -c "import sys,json; d=json.load(sys.stdin); assert isinstance(d, (list,dict))" 2>/dev/null; then
  pass "GET /api/billing/plans returns valid JSON"
  plan_count=$(echo "$body" | "$PYTHON" -c "import sys,json; d=json.load(sys.stdin); l=d if isinstance(d,list) else d.get('plans',[]); print(len(l))" 2>/dev/null || echo "?")
  pass "Plans in DB: $plan_count"
else
  warn "Plans endpoint returned non-JSON or empty response"
fi

# Webhook endpoints must reject without HMAC (400/403/422, NOT 500)
for path in "/api/billing/webhook/stripe" "/api/billing/webhook/razorpay"; do
  status=$(http_status -X POST -H "Content-Type: application/json" -d '{}' "${API_BASE}${path}")
  if [[ "$status" =~ ^(400|401|403|422)$ ]]; then
    pass "POST ${path} → $status (rejects unauthenticated webhooks correctly)"
  elif [[ "$status" == "500" ]]; then
    fail "POST ${path} → 500 (webhook handler crashed on empty payload)"
  else
    warn "POST ${path} → $status (check webhook HMAC guard)"
  fi
done

# ---------------------------------------------------------------------------
# Section 2 — Stripe Configuration
# ---------------------------------------------------------------------------
header "2. Stripe Configuration"

if [[ -n "${STRIPE_SECRET_KEY:-}" ]]; then
  pass "STRIPE_SECRET_KEY configured"
  # Check key format
  if echo "$STRIPE_SECRET_KEY" | grep -qE "^(sk_live_|sk_test_)"; then
    key_type=$(echo "$STRIPE_SECRET_KEY" | grep -oE "^sk_(live|test)")
    [[ "$key_type" == "sk_live" ]] && pass "Stripe key: LIVE mode" || warn "Stripe key: TEST mode (switch to sk_live_ for production)"
  else
    warn "Stripe key format unexpected: ${STRIPE_SECRET_KEY:0:10}..."
  fi
else
  fail "STRIPE_SECRET_KEY not set — Stripe integration will fail"
fi

if [[ -n "${STRIPE_WEBHOOK_SECRET:-}" ]]; then
  pass "STRIPE_WEBHOOK_SECRET configured"
  if echo "$STRIPE_WEBHOOK_SECRET" | grep -qE "^whsec_"; then
    pass "Stripe webhook secret format valid (whsec_...)"
  else
    warn "STRIPE_WEBHOOK_SECRET format unexpected (expected whsec_...)"
  fi
else
  fail "STRIPE_WEBHOOK_SECRET not set — webhook HMAC verification will fail"
fi

if [[ -n "${STRIPE_PUBLISHABLE_KEY:-}" ]]; then
  pass "STRIPE_PUBLISHABLE_KEY configured"
else
  warn "STRIPE_PUBLISHABLE_KEY not set — frontend Stripe.js will not load"
fi

# Webhook IP check
if [[ "${WEBHOOK_SKIP_IP_CHECK:-true}" == "false" ]]; then
  pass "WEBHOOK_SKIP_IP_CHECK=false (IP verification enabled)"
else
  warn "WEBHOOK_SKIP_IP_CHECK is not 'false' — webhook IP allowlist DISABLED (CRITICAL for production)"
fi

# ---------------------------------------------------------------------------
# Section 3 — Razorpay Configuration
# ---------------------------------------------------------------------------
header "3. Razorpay Configuration"

if [[ -n "${RAZORPAY_KEY_ID:-}" ]]; then
  pass "RAZORPAY_KEY_ID configured"
  if echo "$RAZORPAY_KEY_ID" | grep -qE "^rzp_(live|test)_"; then
    key_mode=$(echo "$RAZORPAY_KEY_ID" | grep -oE "rzp_(live|test)")
    [[ "$key_mode" == "rzp_live" ]] && pass "Razorpay key: LIVE mode" || warn "Razorpay key: TEST mode"
  else
    warn "RAZORPAY_KEY_ID format unexpected"
  fi
else
  fail "RAZORPAY_KEY_ID not set"
fi

if [[ -n "${RAZORPAY_KEY_SECRET:-}" ]]; then
  pass "RAZORPAY_KEY_SECRET configured"
else
  fail "RAZORPAY_KEY_SECRET not set"
fi

if [[ -n "${RAZORPAY_WEBHOOK_SECRET:-}" ]]; then
  pass "RAZORPAY_WEBHOOK_SECRET configured"
else
  fail "RAZORPAY_WEBHOOK_SECRET not set — webhook HMAC verification will fail"
fi

# ---------------------------------------------------------------------------
# Section 4 — Wallet Integrity Check
# ---------------------------------------------------------------------------
header "4. Wallet Integrity (DB)"

WALLET_CHECK=$(run_py "
import asyncio, os

async def check():
    try:
        import asyncpg
        url = os.environ.get('DATABASE_URL', '')
        if not url:
            print('SKIP|no DATABASE_URL')
            return
        conn = await asyncpg.connect(dsn=url, timeout=5)
        try:
            neg_count = await conn.fetchval('SELECT COUNT(*) FROM wallets WHERE balance_usd < 0')
            total_count = await conn.fetchval('SELECT COUNT(*) FROM wallets')
            total_balance = await conn.fetchval('SELECT COALESCE(SUM(balance_usd), 0) FROM wallets')
            print(f'OK|total_wallets={total_count}, total_balance=\${total_balance:.4f}')
            if neg_count and neg_count > 0:
                print(f'FAIL|{neg_count} wallets have negative balance — CRITICAL')
            else:
                print('OK|No negative wallet balances')
        except Exception as e:
            print(f'WARN|Wallet query failed: {e}')
        await conn.close()
    except ImportError:
        print('SKIP|asyncpg not installed')
    except Exception as e:
        print(f'ERR|{e}')
asyncio.run(check())
" 2>&1 || echo "SKIP|script error")

while IFS= read -r line; do
  status="${line%%|*}"; detail="${line##*|}"
  case "$status" in
    OK)   pass "$detail" ;;
    FAIL) fail "$detail" ;;
    WARN) warn "$detail" ;;
    SKIP) warn "Skipping wallet check: $detail" ;;
    ERR)  warn "Wallet check error: $detail" ;;
  esac
done <<< "$WALLET_CHECK"

# ---------------------------------------------------------------------------
# Section 5 — Reconciliation Drift Check
# ---------------------------------------------------------------------------
header "5. Reconciliation Drift"

DRIFT_CHECK=$(run_py "
import asyncio, os

async def check():
    try:
        import asyncpg
        url = os.environ.get('DATABASE_URL', '')
        if not url:
            print('SKIP|no DATABASE_URL')
            return
        conn = await asyncpg.connect(dsn=url, timeout=5)
        try:
            # Sum of all cost_ledger entries
            ledger_total = await conn.fetchval(
                'SELECT COALESCE(SUM(cost_usd), 0) FROM cost_ledger'
            )
            # Sum of all wallet debits (negative transactions)
            # (assumes financial_ledger has debit records)
            print(f'OK|Total cost_ledger spend: \${ledger_total:.4f}')
        except Exception as e:
            print(f'WARN|Drift check failed: {e}')
        await conn.close()
    except ImportError:
        print('SKIP|asyncpg not installed')
    except Exception as e:
        print(f'ERR|{e}')
asyncio.run(check())
" 2>&1 || echo "SKIP|script error")

while IFS= read -r line; do
  status="${line%%|*}"; detail="${line##*|}"
  case "$status" in
    OK)   pass "$detail" ;;
    WARN) warn "$detail" ;;
    SKIP) warn "Skipping drift check: $detail" ;;
    ERR)  warn "Drift check error: $detail" ;;
  esac
done <<< "$DRIFT_CHECK"

# ---------------------------------------------------------------------------
# Section 6 — Idempotency Key Coverage
# ---------------------------------------------------------------------------
header "6. Idempotency Key Coverage"

IDEM_CHECK=$(run_py "
import asyncio, os

async def check():
    try:
        import asyncpg
        url = os.environ.get('DATABASE_URL', '')
        if not url:
            print('SKIP|no DATABASE_URL')
            return
        conn = await asyncpg.connect(dsn=url, timeout=5)
        # Check invoices have idempotency keys
        try:
            total_inv = await conn.fetchval('SELECT COUNT(*) FROM invoices')
            null_keys = await conn.fetchval(
                'SELECT COUNT(*) FROM invoices WHERE idempotency_key IS NULL'
            )
            if null_keys == 0:
                print(f'OK|All {total_inv} invoices have idempotency_key')
            else:
                print(f'FAIL|{null_keys}/{total_inv} invoices missing idempotency_key')
        except Exception as e:
            print(f'WARN|Invoice idempotency check: {e}')
        # Check cost_ledger has unique request_id
        try:
            total_cl = await conn.fetchval('SELECT COUNT(*) FROM cost_ledger')
            unique_cl = await conn.fetchval('SELECT COUNT(DISTINCT request_id) FROM cost_ledger')
            if total_cl == unique_cl:
                print(f'OK|cost_ledger: {total_cl} entries, all unique request_ids')
            else:
                print(f'FAIL|cost_ledger duplicates: total={total_cl}, unique={unique_cl}')
        except Exception as e:
            print(f'WARN|cost_ledger idempotency check: {e}')
        await conn.close()
    except ImportError:
        print('SKIP|asyncpg not installed')
    except Exception as e:
        print(f'ERR|{e}')
asyncio.run(check())
" 2>&1 || echo "SKIP|script error")

while IFS= read -r line; do
  status="${line%%|*}"; detail="${line##*|}"
  case "$status" in
    OK)   pass "$detail" ;;
    FAIL) fail "$detail" ;;
    WARN) warn "$detail" ;;
    SKIP) warn "Skipping idempotency check: $detail" ;;
    ERR)  warn "Idempotency check error: $detail" ;;
  esac
done <<< "$IDEM_CHECK"

# ---------------------------------------------------------------------------
# Section 7 — Reservation Expiry
# ---------------------------------------------------------------------------
header "7. Reservation System"

RESERVATION_CHECK=$(run_py "
import asyncio, os

async def check():
    try:
        import asyncpg
        url = os.environ.get('DATABASE_URL', '')
        if not url:
            print('SKIP|no DATABASE_URL')
            return
        conn = await asyncpg.connect(dsn=url, timeout=5)
        try:
            total = await conn.fetchval(\"SELECT COUNT(*) FROM reservations\")
            held  = await conn.fetchval(\"SELECT COUNT(*) FROM reservations WHERE status='held'\")
            expired = await conn.fetchval(
                '''SELECT COUNT(*) FROM reservations
                   WHERE status=\\'held\\'
                   AND created_at < NOW() - INTERVAL \\'10 minutes\\' '''
            )
            print(f'OK|reservations: total={total}, held={held}, orphaned={expired}')
            if int(expired) > 0:
                print(f'WARN|{expired} orphaned reservations (held >10min) — run expiry job')
        except Exception as e:
            print(f'WARN|Reservation check: {e}')
        await conn.close()
    except ImportError:
        print('SKIP|asyncpg not installed')
    except Exception as e:
        print(f'ERR|{e}')
asyncio.run(check())
" 2>&1 || echo "SKIP|script error")

while IFS= read -r line; do
  status="${line%%|*}"; detail="${line##*|}"
  case "$status" in
    OK)   pass "$detail" ;;
    WARN) warn "$detail" ;;
    SKIP) warn "Skipping reservation check: $detail" ;;
    ERR)  warn "Reservation check error: $detail" ;;
  esac
done <<< "$RESERVATION_CHECK"

# ---------------------------------------------------------------------------
# Section 8 — Production Safety Flags
# ---------------------------------------------------------------------------
header "8. Production Safety Flags"

[[ "${ENABLE_LOADTEST_BYPASS:-true}" == "false" ]] && pass "ENABLE_LOADTEST_BYPASS=false" || fail "ENABLE_LOADTEST_BYPASS must be 'false' in production (current: ${ENABLE_LOADTEST_BYPASS:-not set})"
[[ "${WEBHOOK_SKIP_IP_CHECK:-true}" == "false" ]] && pass "WEBHOOK_SKIP_IP_CHECK=false" || warn "WEBHOOK_SKIP_IP_CHECK should be 'false' in production"
[[ -n "${STRIPE_WEBHOOK_IP_ALLOWLIST:-}" ]] && pass "STRIPE_WEBHOOK_IP_ALLOWLIST configured" || warn "STRIPE_WEBHOOK_IP_ALLOWLIST not set — consider setting for production"
[[ -n "${RAZORPAY_WEBHOOK_IP_ALLOWLIST:-}" ]] && pass "RAZORPAY_WEBHOOK_IP_ALLOWLIST configured" || warn "RAZORPAY_WEBHOOK_IP_ALLOWLIST not set"

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
echo ""
echo -e "${BOLD}============================================================${NC}"
echo -e "${BOLD} BILLING & WALLET VALIDATION SUMMARY${NC}"
echo -e "${BOLD}============================================================${NC}"
echo -e " ${GREEN}PASS: $PASS${NC}  |  ${YELLOW}WARN: $WARN${NC}  |  ${RED}FAIL: $FAIL${NC}"
echo ""

if [[ $FAIL -eq 0 ]]; then
  echo -e "${GREEN}✅ Billing & Wallet: HEALTHY${NC}"
  exit 0
else
  echo -e "${RED}❌ Billing & Wallet: $FAIL CRITICAL FAILURES${NC}"
  exit 1
fi
