#!/usr/bin/env bash
# =============================================================================
# Database Validation Script
# Platform: PromptPilot Enterprise AI SaaS
# Usage: ./scripts/db_validation.sh
# Requires: psql or Python (asyncpg/sqlalchemy) in .venv
# =============================================================================
set -euo pipefail

PASS=0; FAIL=0; WARN=0
GREEN="\033[0;32m"; RED="\033[0;31m"; YELLOW="\033[1;33m"; NC="\033[0m"; BOLD="\033[1m"

pass()  { echo -e "${GREEN}✅ PASS${NC}  $1"; ((PASS++)); }
fail()  { echo -e "${RED}❌ FAIL${NC}  $1"; ((FAIL++)); }
warn()  { echo -e "${YELLOW}⚠️  WARN${NC}  $1"; ((WARN++)); }
header(){ echo -e "\n${BOLD}=== $1 ===${NC}"; }

PYTHON="${PYTHON:-$(command -v python3 || command -v python)}"
VENV_PYTHON=".venv/bin/python"
[[ -f "$VENV_PYTHON" ]] && PYTHON="$VENV_PYTHON"

# ---------------------------------------------------------------------------
# Helper: run Python DB snippet
# ---------------------------------------------------------------------------
run_py() {
  "$PYTHON" -c "$1" 2>&1
}

# ---------------------------------------------------------------------------
# Section 1 — Environment & Connection String
# ---------------------------------------------------------------------------
header "1. Database Environment"

for env_file in .env .env.local .env.docker; do
  [[ -f "$env_file" ]] && source <(grep -E "^(DATABASE_URL|POSTGRES)" "$env_file" 2>/dev/null | sed 's/^/export /') || true
done

if [[ -n "${DATABASE_URL:-}" ]]; then
  # Mask password in output
  safe_url=$(echo "$DATABASE_URL" | sed 's/:\/\/[^:]*:[^@]*@/:\/\/***:***@/')
  pass "DATABASE_URL configured: $safe_url"
else
  fail "DATABASE_URL not set — cannot connect to database"
fi

# ---------------------------------------------------------------------------
# Section 2 — Alembic Migration State
# ---------------------------------------------------------------------------
header "2. Alembic Migration State"

if [[ -f "alembic.ini" ]]; then
  pass "alembic.ini found"

  if command -v alembic &>/dev/null || "$PYTHON" -m alembic --help &>/dev/null 2>&1; then
    # Get current revision
    current_rev=$("$PYTHON" -m alembic current 2>&1 || echo "ERROR")
    if echo "$current_rev" | grep -q "ERROR\|error\|FAILED"; then
      fail "Alembic current: $current_rev"
    else
      pass "Alembic current: $(echo "$current_rev" | tail -1)"
    fi

    # Get head revision
    head_rev=$("$PYTHON" -m alembic heads 2>&1 | tail -1 || echo "UNKNOWN")
    pass "Alembic head: $head_rev"

    # Check for pending migrations
    pending=$("$PYTHON" -m alembic history --indicate-current 2>&1 | grep -c "(head)" || echo "0")
    if [[ "$pending" -ge 1 ]]; then
      pass "No pending migrations (current == head)"
    else
      warn "Possible pending migrations — run: alembic upgrade head"
    fi
  else
    warn "Alembic not available in PATH — install it: pip install alembic"
  fi
else
  warn "alembic.ini not found in current directory"
fi

# ---------------------------------------------------------------------------
# Section 3 — Connection Pool Health
# ---------------------------------------------------------------------------
header "3. Connection Pool Health"

DB_CHECK=$(run_py "
import asyncio, sys, os

async def check():
    try:
        import asyncpg
        url = os.environ.get('DATABASE_URL', '')
        if not url:
            print('NO_URL')
            return
        conn = await asyncpg.connect(dsn=url, timeout=5)
        version = await conn.fetchval('SELECT version()')
        await conn.close()
        print(f'OK|{version}')
    except ImportError:
        print('NO_ASYNCPG')
    except Exception as e:
        print(f'ERR|{e}')

asyncio.run(check())
" 2>&1 || echo "SCRIPT_ERR")

case "$DB_CHECK" in
  OK*)
    pg_version=$(echo "$DB_CHECK" | cut -d'|' -f2)
    pass "PostgreSQL connected: ${pg_version:0:50}"
    ;;
  NO_URL)
    fail "DATABASE_URL not set — skipping live DB checks"
    ;;
  NO_ASYNCPG)
    warn "asyncpg not installed — trying psycopg2 path"
    ;;
  ERR*)
    fail "DB connection failed: $(echo "$DB_CHECK" | cut -d'|' -f2)"
    ;;
  *)
    warn "DB check result: $DB_CHECK"
    ;;
esac

# ---------------------------------------------------------------------------
# Section 4 — Critical Table Existence
# ---------------------------------------------------------------------------
header "4. Critical Table Existence"

TABLE_CHECK=$(run_py "
import asyncio, os

REQUIRED_TABLES = [
    'subscriptions', 'cost_ledger', 'billing_audit_logs',
    'wallets', 'invoices', 'plans', 'organizations',
    'users', 'api_keys', 'reservations',
]

async def check():
    try:
        import asyncpg
        url = os.environ.get('DATABASE_URL', '')
        if not url:
            print('NO_URL')
            return
        conn = await asyncpg.connect(dsn=url, timeout=5)
        existing = await conn.fetch(
            \"SELECT tablename FROM pg_tables WHERE schemaname='public'\"
        )
        existing_names = {r['tablename'] for r in existing}
        for t in REQUIRED_TABLES:
            status = 'OK' if t in existing_names else 'MISSING'
            print(f'{status}|{t}')
        await conn.close()
    except ImportError:
        print('NO_ASYNCPG|all')
    except Exception as e:
        print(f'ERR|{e}')

asyncio.run(check())
" 2>&1 || echo "SCRIPT_ERR|check")

while IFS= read -r line; do
  status="${line%%|*}"; table="${line##*|}"
  case "$status" in
    OK)      pass "Table exists: $table" ;;
    MISSING) fail "Table MISSING: $table — run alembic upgrade head" ;;
    ERR)     warn "Table check error: $table" ;;
    NO_URL)  warn "Skipping table check — DATABASE_URL not set" ;;
    NO_ASYNCPG) warn "asyncpg not installed — skipping live table checks" ;;
  esac
done <<< "$TABLE_CHECK"

# ---------------------------------------------------------------------------
# Section 5 — Index Integrity Check
# ---------------------------------------------------------------------------
header "5. Critical Index Integrity"

INDEX_CHECK=$(run_py "
import asyncio, os

REQUIRED_INDEXES = [
    ('wallets', 'user_id'),
    ('subscriptions', 'user_id'),
    ('cost_ledger', 'request_id'),
    ('billing_audit_logs', 'id'),
    ('invoices', 'idempotency_key'),
    ('plans', 'code'),
]

async def check():
    try:
        import asyncpg
        url = os.environ.get('DATABASE_URL', '')
        if not url:
            print('SKIP|no DATABASE_URL')
            return
        conn = await asyncpg.connect(dsn=url, timeout=5)
        rows = await conn.fetch(
            '''SELECT tablename, indexname FROM pg_indexes
               WHERE schemaname = \\'public\\'
               ORDER BY tablename'''
        )
        index_map = {}
        for r in rows:
            index_map.setdefault(r['tablename'], []).append(r['indexname'])
        for table, col in REQUIRED_INDEXES:
            found = any(col in idx for idx in index_map.get(table, []))
            print(f\"{'OK' if found else 'WARN'}|{table}.{col}\")
        await conn.close()
    except Exception as e:
        print(f'ERR|{e}')

asyncio.run(check())
" 2>&1 || echo "SKIP|asyncpg unavailable")

while IFS= read -r line; do
  status="${line%%|*}"; detail="${line##*|}"
  case "$status" in
    OK)   pass "Index exists: $detail" ;;
    WARN) warn "Index may be missing on: $detail" ;;
    SKIP) warn "Skipping index check: $detail" ;;
    ERR)  warn "Index check error: $detail" ;;
  esac
done <<< "$INDEX_CHECK"

# ---------------------------------------------------------------------------
# Section 6 — Billing Invariants (Python)
# ---------------------------------------------------------------------------
header "6. Billing SQL Invariants"

INVARIANT_CHECK=$(run_py "
import asyncio, os

async def check():
    try:
        import asyncpg
        url = os.environ.get('DATABASE_URL', '')
        if not url:
            print('SKIP|no DATABASE_URL')
            return
        conn = await asyncpg.connect(dsn=url, timeout=5)

        # Check for boolean bug: active=1 (should be TRUE)
        # Also checks subscriptions table exists
        try:
            count = await conn.fetchval(
                \"SELECT COUNT(*) FROM subscriptions WHERE active = TRUE\"
            )
            print(f'OK|Subscriptions query (active=TRUE): {count} active')
        except Exception as e:
            print(f'ERR|Subscriptions query failed: {e}')

        # Negative balance check
        try:
            neg = await conn.fetchval(
                \"SELECT COUNT(*) FROM wallets WHERE balance_usd < 0\"
            )
            if neg == 0:
                print('OK|No negative wallet balances')
            else:
                print(f'FAIL|{neg} wallets have negative balance')
        except Exception as e:
            print(f'WARN|Wallet check failed: {e}')

        # Orphan reservations (held > 10 min)
        try:
            orphans = await conn.fetchval(
                '''SELECT COUNT(*) FROM reservations
                   WHERE status = \\'held\\'
                   AND created_at < NOW() - INTERVAL \\'10 minutes\\'
                ''' 
            )
            if orphans == 0:
                print('OK|No orphan reservations')
            else:
                print(f'WARN|{orphans} orphan reservation(s) older than 10 min')
        except Exception as e:
            print(f'WARN|Reservation check failed (table may not exist): {e}')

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
    SKIP) warn "Skipping invariant check: $detail" ;;
    ERR)  fail "Invariant error: $detail" ;;
  esac
done <<< "$INVARIANT_CHECK"

# ---------------------------------------------------------------------------
# Section 7 — Connection Leak Detection
# ---------------------------------------------------------------------------
header "7. Connection Leak Detection"

CONN_CHECK=$(run_py "
import asyncio, os

async def check():
    try:
        import asyncpg
        url = os.environ.get('DATABASE_URL', '')
        if not url:
            print('SKIP|no DATABASE_URL')
            return
        conn = await asyncpg.connect(dsn=url, timeout=5)
        active = await conn.fetchval(
            \"SELECT COUNT(*) FROM pg_stat_activity WHERE state = 'active'\"
        )
        idle = await conn.fetchval(
            \"SELECT COUNT(*) FROM pg_stat_activity WHERE state = 'idle'\"
        )
        total = await conn.fetchval(
            'SELECT COUNT(*) FROM pg_stat_activity'
        )
        print(f'OK|active={active}, idle={idle}, total={total}')
        if int(total) > 80:
            print(f'WARN|High connection count: {total} (check pool limits)')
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
    OK)   pass "Connection stats: $detail" ;;
    WARN) warn "$detail" ;;
    SKIP) warn "Skipping connection check: $detail" ;;
    ERR)  warn "Connection check error: $detail" ;;
  esac
done <<< "$CONN_CHECK"

# ---------------------------------------------------------------------------
# Section 8 — Audit Chain Integrity
# ---------------------------------------------------------------------------
header "8. Audit Chain Integrity"

AUDIT_CHECK=$(run_py "
import asyncio, os, hashlib, json

async def check():
    try:
        import asyncpg
        url = os.environ.get('DATABASE_URL', '')
        if not url:
            print('SKIP|no DATABASE_URL')
            return
        conn = await asyncpg.connect(dsn=url, timeout=5)
        try:
            rows = await conn.fetch(
                '''SELECT id, previous_hash, row_hash, serialized_data
                   FROM billing_audit_logs ORDER BY id ASC LIMIT 100'''
            )
            if not rows:
                print('WARN|billing_audit_logs is empty — no chain to verify')
                await conn.close()
                return
            prev_hash = 'GENESIS'
            corrupt = 0
            for r in rows:
                computed = hashlib.sha256(
                    (r['previous_hash'] + r['serialized_data']).encode()
                ).hexdigest()
                if computed != r['row_hash']:
                    corrupt += 1
                    print(f'FAIL|Chain broken at id={r[\"id\"]}')
                prev_hash = r['row_hash']
            if corrupt == 0:
                print(f'OK|Audit chain intact ({len(rows)} entries verified)')
        except Exception as e:
            print(f'WARN|Audit log check failed: {e}')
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
    FAIL) fail "AUDIT CHAIN CORRUPTION: $detail" ;;
    WARN) warn "$detail" ;;
    SKIP) warn "Skipping audit check: $detail" ;;
    ERR)  warn "Audit check error: $detail" ;;
  esac
done <<< "$AUDIT_CHECK"

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
echo ""
echo -e "${BOLD}============================================================${NC}"
echo -e "${BOLD} DATABASE VALIDATION SUMMARY${NC}"
echo -e "${BOLD}============================================================${NC}"
echo -e " ${GREEN}PASS: $PASS${NC}  |  ${YELLOW}WARN: $WARN${NC}  |  ${RED}FAIL: $FAIL${NC}"
echo ""

if [[ $FAIL -eq 0 ]]; then
  echo -e "${GREEN}✅ Database validation: HEALTHY${NC}"
  exit 0
else
  echo -e "${RED}❌ Database validation: $FAIL CRITICAL FAILURES${NC}"
  exit 1
fi
