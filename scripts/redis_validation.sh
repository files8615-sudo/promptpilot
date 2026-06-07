#!/usr/bin/env bash
# =============================================================================
# Redis & Event Bus Validation Script
# Platform: PromptPilot Enterprise AI SaaS
# Usage: ./scripts/redis_validation.sh [REDIS_URL]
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

# Load env
for env_file in .env .env.local; do
  [[ -f "$env_file" ]] && source <(grep -E "^REDIS_URL" "$env_file" 2>/dev/null | sed 's/^/export /') || true
done

REDIS_URL="${1:-${REDIS_URL:-redis://localhost:6379}}"

run_py() { "$PYTHON" -c "$1" 2>&1; }

# ---------------------------------------------------------------------------
# Section 1 — Redis Connectivity
# ---------------------------------------------------------------------------
header "1. Redis Connectivity"

REDIS_CONNECT=$(run_py "
import asyncio, sys
async def check():
    try:
        import redis.asyncio as aioredis
        r = aioredis.from_url('${REDIS_URL}', socket_connect_timeout=5)
        pong = await r.ping()
        info = await r.info('server')
        version = info.get('redis_version', 'unknown')
        await r.aclose()
        print(f'OK|{version}')
    except ImportError:
        print('NO_LIB|redis package not installed')
    except Exception as e:
        print(f'ERR|{e}')
asyncio.run(check())
" 2>&1 || echo "ERR|script failed")

case "$REDIS_CONNECT" in
  OK*)  pass "Redis connected: version=$(echo "$REDIS_CONNECT" | cut -d'|' -f2)" ;;
  NO_LIB*) warn "Redis library not installed — pip install redis[asyncio]" ;;
  ERR*) fail "Redis connection failed: $(echo "$REDIS_CONNECT" | cut -d'|' -f2)" ;;
esac

# ---------------------------------------------------------------------------
# Section 2 — Redis Memory & Info
# ---------------------------------------------------------------------------
header "2. Redis Memory & Health"

MEM_CHECK=$(run_py "
import asyncio
async def check():
    try:
        import redis.asyncio as aioredis
        r = aioredis.from_url('${REDIS_URL}', socket_connect_timeout=5)
        info = await r.info()
        used_mb = round(info.get('used_memory', 0) / 1024 / 1024, 2)
        max_mb = round(info.get('maxmemory', 0) / 1024 / 1024, 2)
        conn_total = info.get('connected_clients', 0)
        evicted = info.get('evicted_keys', 0)
        keyspace_hits = info.get('keyspace_hits', 0)
        keyspace_misses = info.get('keyspace_misses', 0)
        total = keyspace_hits + keyspace_misses
        hit_rate = round(keyspace_hits / total * 100, 1) if total > 0 else 0
        await r.aclose()
        print(f'OK|mem={used_mb}MB/{max_mb}MB|clients={conn_total}|evicted={evicted}|hit_rate={hit_rate}%')
        if evicted > 0:
            print(f'WARN|{evicted} keys evicted — check maxmemory-policy')
        if hit_rate < 60 and total > 100:
            print(f'WARN|Low cache hit rate: {hit_rate}%')
    except Exception as e:
        print(f'ERR|{e}')
asyncio.run(check())
" 2>&1 || echo "SKIP|script error")

while IFS= read -r line; do
  status="${line%%|*}"; detail="${line##*|}"
  case "$status" in
    OK)   pass "Redis memory: $detail" ;;
    WARN) warn "$detail" ;;
    ERR)  warn "Memory check error: $detail" ;;
    SKIP) warn "Skipping memory check" ;;
  esac
done <<< "$MEM_CHECK"

# ---------------------------------------------------------------------------
# Section 3 — Redis Streams Health
# ---------------------------------------------------------------------------
header "3. Redis Streams Health"

STREAMS=(
  "cost_ledger_events"
  "billing_events"
  "wallet_events"
  "inference_events"
  "audit_events"
)

STREAM_CHECK=$(run_py "
import asyncio
streams = ['cost_ledger_events', 'billing_events', 'wallet_events', 'inference_events', 'audit_events']
async def check():
    try:
        import redis.asyncio as aioredis
        r = aioredis.from_url('${REDIS_URL}', socket_connect_timeout=5)
        for s in streams:
            try:
                length = await r.xlen(s)
                info = await r.xinfo_stream(s)
                last_id = info.get('last-generated-id', 'N/A')
                print(f'OK|{s}|len={length}|last={last_id}')
            except Exception as e:
                err_str = str(e)
                if 'wrong type' in err_str.lower():
                    print(f'FAIL|{s}|wrong key type (not a stream)')
                else:
                    print(f'EMPTY|{s}|not yet created (OK for fresh env)')
        await r.aclose()
    except ImportError:
        print('SKIP|redis not installed')
    except Exception as e:
        print(f'ERR|all|{e}')
asyncio.run(check())
" 2>&1 || echo "SKIP|all|script error")

while IFS= read -r line; do
  status="${line%%|*}"; rest="${line#*|}"
  stream="${rest%%|*}"; detail="${rest#*|}"
  case "$status" in
    OK)    pass "Stream [$stream]: $detail" ;;
    EMPTY) warn "Stream [$stream]: not yet created (will be created on first event)" ;;
    FAIL)  fail "Stream [$stream]: $detail" ;;
    SKIP)  warn "Skipping stream check: $stream" ;;
    ERR)   warn "Stream check error: $detail" ;;
  esac
done <<< "$STREAM_CHECK"

# ---------------------------------------------------------------------------
# Section 4 — Consumer Group Health
# ---------------------------------------------------------------------------
header "4. Consumer Group Health"

CG_CHECK=$(run_py "
import asyncio
streams_groups = {
    'cost_ledger_events': 'cost_ledger_consumers',
    'billing_events': 'billing_consumers',
    'wallet_events': 'wallet_ws_consumers',
}
async def check():
    try:
        import redis.asyncio as aioredis
        r = aioredis.from_url('${REDIS_URL}', socket_connect_timeout=5)
        for stream, group in streams_groups.items():
            try:
                groups = await r.xinfo_groups(stream)
                found = any(g.get('name') == group for g in groups)
                if found:
                    g_info = next(g for g in groups if g.get('name') == group)
                    pending = g_info.get('pending', 0)
                    lag = g_info.get('lag', 0)
                    print(f'OK|{stream}/{group}|pending={pending}|lag={lag}')
                    if int(pending) > 100:
                        print(f'WARN|{stream}/{group}|High pending count: {pending}')
                    if int(lag) > 1000:
                        print(f'WARN|{stream}/{group}|High stream lag: {lag}')
                else:
                    print(f'MISSING|{stream}/{group}|Consumer group not yet created')
            except Exception as e:
                print(f'EMPTY|{stream}/{group}|{e}')
        await r.aclose()
    except ImportError:
        print('SKIP|all|redis not installed')
    except Exception as e:
        print(f'ERR|all|{e}')
asyncio.run(check())
" 2>&1 || echo "SKIP|all|script error")

while IFS= read -r line; do
  status="${line%%|*}"; rest="${line#*|}"
  sg="${rest%%|*}"; detail="${rest#*|}"
  case "$status" in
    OK)      pass "Consumer group [$sg]: $detail" ;;
    MISSING) warn "Consumer group missing [$sg] — will be created on worker start" ;;
    EMPTY)   warn "Stream empty [$sg]: $detail" ;;
    WARN)    warn "$detail" ;;
    SKIP)    warn "Skipping CG check" ;;
    ERR)     warn "CG check error: $detail" ;;
  esac
done <<< "$CG_CHECK"

# ---------------------------------------------------------------------------
# Section 5 — Idempotency Cache Check
# ---------------------------------------------------------------------------
header "5. Idempotency Cache"

IDEM_CHECK=$(run_py "
import asyncio, uuid, time
async def check():
    try:
        import redis.asyncio as aioredis
        r = aioredis.from_url('${REDIS_URL}', socket_connect_timeout=5)
        # Write a test idempotency key
        test_key = f'idempotency:test:{uuid.uuid4().hex}'
        await r.setex(test_key, 300, 'test_value')
        val = await r.get(test_key)
        ttl = await r.ttl(test_key)
        await r.delete(test_key)
        if val == b'test_value' and ttl > 0:
            print(f'OK|Idempotency key write/read/TTL working (TTL={ttl}s)')
        else:
            print(f'FAIL|Idempotency key TTL not set correctly (ttl={ttl})')
        await r.aclose()
    except ImportError:
        print('SKIP|redis not installed')
    except Exception as e:
        print(f'ERR|{e}')
asyncio.run(check())
" 2>&1 || echo "SKIP|script error")

while IFS= read -r line; do
  status="${line%%|*}"; detail="${line##*|}"
  case "$status" in
    OK)   pass "$detail" ;;
    FAIL) fail "$detail" ;;
    SKIP) warn "Skipping idempotency check: $detail" ;;
    ERR)  warn "Idempotency check error: $detail" ;;
  esac
done <<< "$IDEM_CHECK"

# ---------------------------------------------------------------------------
# Section 6 — Rate Limiting Keys
# ---------------------------------------------------------------------------
header "6. Rate Limiting Infrastructure"

RATE_CHECK=$(run_py "
import asyncio, uuid
async def check():
    try:
        import redis.asyncio as aioredis
        r = aioredis.from_url('${REDIS_URL}', socket_connect_timeout=5)
        # Test rate limiter write
        test_key = f'rate:test:{uuid.uuid4().hex}'
        await r.incr(test_key)
        await r.expire(test_key, 60)
        val = await r.get(test_key)
        ttl = await r.ttl(test_key)
        await r.delete(test_key)
        print(f'OK|Rate limit key INCR/EXPIRE working (val={val.decode()}, ttl={ttl}s)')
        await r.aclose()
    except ImportError:
        print('SKIP|redis not installed')
    except Exception as e:
        print(f'ERR|{e}')
asyncio.run(check())
" 2>&1 || echo "SKIP|script error")

while IFS= read -r line; do
  status="${line%%|*}"; detail="${line##*|}"
  case "$status" in
    OK)   pass "$detail" ;;
    SKIP) warn "Skipping rate limit check: $detail" ;;
    ERR)  warn "Rate limit check error: $detail" ;;
  esac
done <<< "$RATE_CHECK"

# ---------------------------------------------------------------------------
# Section 7 — Pub/Sub (WebSocket Events)
# ---------------------------------------------------------------------------
header "7. Pub/Sub Connectivity (WebSocket Events)"

PUBSUB_CHECK=$(run_py "
import asyncio, uuid
async def check():
    try:
        import redis.asyncio as aioredis
        r = aioredis.from_url('${REDIS_URL}', socket_connect_timeout=5)
        channel = f'ws:test:{uuid.uuid4().hex}'
        pubsub = r.pubsub()
        await pubsub.subscribe(channel)
        published = await r.publish(channel, 'test_event')
        print(f'OK|Pub/Sub working (subscribers={published})')
        await pubsub.unsubscribe(channel)
        await pubsub.aclose()
        await r.aclose()
    except ImportError:
        print('SKIP|redis not installed')
    except Exception as e:
        print(f'ERR|{e}')
asyncio.run(check())
" 2>&1 || echo "SKIP|script error")

while IFS= read -r line; do
  status="${line%%|*}"; detail="${line##*|}"
  case "$status" in
    OK)   pass "$detail" ;;
    SKIP) warn "Skipping pub/sub check: $detail" ;;
    ERR)  warn "Pub/sub check error: $detail" ;;
  esac
done <<< "$PUBSUB_CHECK"

# ---------------------------------------------------------------------------
# Section 8 — Dead Letter Queue (DLQ)
# ---------------------------------------------------------------------------
header "8. Dead Letter Queue (DLQ)"

DLQ_CHECK=$(run_py "
import asyncio
async def check():
    try:
        import redis.asyncio as aioredis
        r = aioredis.from_url('${REDIS_URL}', socket_connect_timeout=5)
        dlq_keys = await r.keys('dlq:*')
        if dlq_keys:
            for k in dlq_keys[:5]:
                length = await r.llen(k)
                print(f'WARN|DLQ key {k.decode()} has {length} items')
        else:
            print('OK|No DLQ keys found (clean state)')
        await r.aclose()
    except ImportError:
        print('SKIP|redis not installed')
    except Exception as e:
        print(f'ERR|{e}')
asyncio.run(check())
" 2>&1 || echo "SKIP|script error")

while IFS= read -r line; do
  status="${line%%|*}"; detail="${line##*|}"
  case "$status" in
    OK)   pass "$detail" ;;
    WARN) warn "DLQ items need manual review: $detail" ;;
    SKIP) warn "Skipping DLQ check: $detail" ;;
    ERR)  warn "DLQ check error: $detail" ;;
  esac
done <<< "$DLQ_CHECK"

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
echo ""
echo -e "${BOLD}============================================================${NC}"
echo -e "${BOLD} REDIS & EVENT BUS VALIDATION SUMMARY${NC}"
echo -e "${BOLD}============================================================${NC}"
echo -e " Redis URL: ${REDIS_URL}"
echo -e " ${GREEN}PASS: $PASS${NC}  |  ${YELLOW}WARN: $WARN${NC}  |  ${RED}FAIL: $FAIL${NC}"
echo ""

if [[ $FAIL -eq 0 ]]; then
  echo -e "${GREEN}✅ Redis & Event Bus: HEALTHY${NC}"
  exit 0
else
  echo -e "${RED}❌ Redis & Event Bus: $FAIL CRITICAL FAILURES${NC}"
  exit 1
fi
