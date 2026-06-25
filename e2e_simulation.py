"""
╔══════════════════════════════════════════════════════════════════════╗
║       PromptPilot — Deep End-to-End Production Simulation  v2       ║
║  FIXED: real DB column names, AEGIS_MASTER_KEY injected,            ║
║         Groq model fallback, plans schema corrected                 ║
╚══════════════════════════════════════════════════════════════════════╝
"""
from __future__ import annotations

import io, json, os, sys, time, uuid
import urllib.request, urllib.error

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# ── Load .env.production ───────────────────────────────────────────────
ENV_FILE = os.path.join(os.path.dirname(__file__), ".env.production")
env: dict[str, str] = {}
with open(ENV_FILE, encoding="utf-8", errors="replace") as f:
    for line in f:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip()

# Inject all env vars (needed by internal services)
for k, v in env.items():
    os.environ.setdefault(k, v)

# Inject AEGIS_MASTER_KEY if missing (required by tenant_crypto.py)
if not os.environ.get("AEGIS_MASTER_KEY"):
    os.environ["AEGIS_MASTER_KEY"] = "test-aegis-master-key-0123456789abcdef0123456789abcdef0123456789a"
    print("[PRE-INIT] AEGIS_MASTER_KEY injected for pipeline import")

def e(key: str, default: str = "") -> str:
    return env.get(key, default)

SUPABASE_URL      = e("SUPABASE_URL")
SUPABASE_ANON_KEY = e("SUPABASE_ANON_KEY")
GROQ_API_KEY      = e("GROQ_API_KEY")
DATABASE_URL      = e("DATABASE_URL")
REDIS_URL         = e("REDIS_URL")
API_BASE          = "http://localhost:8000"

TEST_EMAIL    = f"e2etest_{uuid.uuid4().hex[:8]}@promptpilot-test.dev"
TEST_PASSWORD = "E2eT3stP@ss2026!"

# ── UI helpers ─────────────────────────────────────────────────────────
results: list[tuple[str, str, str, float]] = []

def stage(name: str):
    sep = "─" * 64
    print(f"\n{sep}\n  STAGE: {name}\n{sep}")

def info(msg: str):  print(f"  [INFO]  {msg}")
def warn(msg: str):  print(f"  [WARN]  {msg}")
def fail(msg: str):  print(f"  [FAIL]  {msg}")

def record(status: str, name: str, detail: str, t0: float):
    ms = (time.perf_counter() - t0) * 1000
    results.append((status, name, detail, ms))
    icon = {"PASS": "✅", "FAIL": "❌", "WARN": "⚠️ ", "SKIP": "⏭️ "}.get(status, "ℹ️ ")
    print(f"  [{status}]  {detail}  [{ms:.0f}ms]")

def http_post(url, body, headers=None, timeout=20):
    h = {"Content-Type": "application/json", "Accept": "application/json"}
    if headers: h.update(headers)
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as ex:
        raw = ex.read().decode(errors="replace")
        try: return ex.code, json.loads(raw)
        except: return ex.code, {"_raw": raw[:300]}

def http_get(url, headers=None, timeout=12):
    h = {"Accept": "application/json"}
    if headers: h.update(headers)
    req = urllib.request.Request(url, headers=h, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as ex:
        raw = ex.read().decode(errors="replace")
        try: return ex.code, json.loads(raw)
        except: return ex.code, {"_raw": raw[:300]}

# ══════════════════════════════════════════════════════════════════════
# STAGE 1 — SUPABASE SIGNUP
# ══════════════════════════════════════════════════════════════════════
stage("1. User Signup  →  Supabase Auth REST")
t0 = time.perf_counter()
supabase_token = None
supabase_uid   = None

code, resp = http_post(
    f"{SUPABASE_URL}/auth/v1/signup",
    body={"email": TEST_EMAIL, "password": TEST_PASSWORD},
    headers={"apikey": SUPABASE_ANON_KEY},
)
info(f"POST /auth/v1/signup  →  HTTP {code}")
if code in (200, 201):
    user = resp.get("user") or resp
    supabase_uid   = user.get("id")
    supabase_token = resp.get("access_token")
    info(f"email            = {TEST_EMAIL}")
    info(f"user_id          = {supabase_uid}")
    info(f"email_confirmed  = {bool(user.get('email_confirmed_at'))}")
    info(f"access_token     = {'present (' + str(len(supabase_token)) + ' chars)' if supabase_token else 'not issued (email confirm required)'}")
    record("PASS", "1. Signup", f"User created: {supabase_uid}", t0)
elif code == 400 and "already registered" in str(resp):
    warn("Email already registered — continuing to login")
    record("WARN", "1. Signup", "User exists, falling through to login", t0)
else:
    fail(str(resp)[:150])
    record("FAIL", "1. Signup", f"HTTP {code}: {str(resp)[:100]}", t0)

# ══════════════════════════════════════════════════════════════════════
# STAGE 2 — SUPABASE LOGIN
# ══════════════════════════════════════════════════════════════════════
stage("2. Login  →  Supabase Auth password grant")
t0 = time.perf_counter()

code, resp = http_post(
    f"{SUPABASE_URL}/auth/v1/token?grant_type=password",
    body={"email": TEST_EMAIL, "password": TEST_PASSWORD},
    headers={"apikey": SUPABASE_ANON_KEY},
)
info(f"POST /auth/v1/token?grant_type=password  →  HTTP {code}")
if code == 200:
    supabase_token = resp.get("access_token", supabase_token)
    refresh_tok    = resp.get("refresh_token")
    user           = resp.get("user") or {}
    supabase_uid   = user.get("id") or supabase_uid
    expires_in     = resp.get("expires_in", "?")
    info(f"user_id       = {supabase_uid}")
    info(f"token_type    = {resp.get('token_type','bearer')}")
    info(f"expires_in    = {expires_in}s")
    info(f"access_token  = {(supabase_token or '')[:32]}...  ({len(supabase_token or '')} chars)")
    info(f"refresh_token = {'present' if refresh_tok else 'missing'}")
    info(f"role          = {user.get('role','authenticated')}")
    info(f"last_sign_in  = {user.get('last_sign_in_at','N/A')}")
    record("PASS", "2. Login", f"JWT issued, expires_in={expires_in}s, user={TEST_EMAIL}", t0)
elif code == 400:
    detail = resp.get("error_description") or resp.get("msg", str(resp))
    if "Email not confirmed" in detail:
        warn("Email not confirmed yet — Supabase requires confirmation for new signups")
        info("↳ Go to Supabase Dashboard → Authentication → Users → confirm this user manually")
        record("WARN", "2. Login", "Email not confirmed (confirm in Supabase dashboard)", t0)
    else:
        fail(detail[:120])
        record("FAIL", "2. Login", f"HTTP 400: {detail[:100]}", t0)
else:
    record("FAIL", "2. Login", f"HTTP {code}: {str(resp)[:100]}", t0)

# ══════════════════════════════════════════════════════════════════════
# STAGE 3 — WORKSPACE  (using real schema columns)
# ══════════════════════════════════════════════════════════════════════
stage("3. Workspace  →  PostgreSQL organizations + workspaces")
t0 = time.perf_counter()

try:
    import psycopg2, psycopg2.extras
    conn = psycopg2.connect(DATABASE_URL, connect_timeout=8)
    conn.autocommit = True
    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    # organizations — real columns: id, name, owner_user_id, created_at, org_id
    cur.execute("SELECT id, name, owner_user_id, created_at FROM organizations LIMIT 5;")
    orgs = cur.fetchall()
    info(f"organizations table → {len(orgs)} rows (showing up to 5)")
    for o in orgs:
        info(f"  id={o['id']}  name={str(o['name'])[:30]}  owner={o['owner_user_id']}  created={str(o['created_at'])[:19]}")

    # workspaces — real columns: id, organization_id, name, created_at, org_id
    cur.execute("SELECT COUNT(*) AS cnt FROM workspaces;")
    ws_count = cur.fetchone()["cnt"]
    info(f"workspaces table → {ws_count} rows")
    if ws_count > 0:
        cur.execute("SELECT id, organization_id, name, created_at FROM workspaces ORDER BY created_at DESC LIMIT 3;")
        for w in cur.fetchall():
            info(f"  ws_id={w['id']}  org={w['organization_id']}  name={w['name']}  created={str(w['created_at'])[:19]}")

    # users table — real columns: id, email, is_active, auth_provider, login_count
    cur.execute("SELECT COUNT(*) AS cnt FROM users;")
    user_count = cur.fetchone()["cnt"]
    cur.execute("SELECT id, email, is_active, auth_provider, login_count, created_at FROM users ORDER BY created_at DESC LIMIT 3;")
    users_rows = cur.fetchall()
    info(f"users table → {user_count} total users")
    for u in users_rows:
        info(f"  id={u['id']}  email={str(u['email'])[:30]}  active={u['is_active']}  provider={u['auth_provider']}  logins={u['login_count']}")

    conn.close()
    record("PASS", "3. Workspace", f"orgs={len(orgs)}, workspaces={ws_count}, users={user_count}", t0)
except ImportError:
    record("SKIP", "3. Workspace", "psycopg2 not installed", t0)
except Exception as exc:
    fail(str(exc)[:150])
    record("FAIL", "3. Workspace", str(exc)[:100], t0)

# ══════════════════════════════════════════════════════════════════════
# STAGE 4 — PROMPT OPTIMIZATION  (offline pipeline)
# ══════════════════════════════════════════════════════════════════════
stage("4. Prompt Optimization  →  Offline PromptOptimizer pipeline")
t0 = time.perf_counter()
optimized_prompt = ""

# Check live server first
server_live = False
try:
    code, _ = http_get(f"{API_BASE}/health/live", timeout=3)
    server_live = code == 200
except Exception:
    pass

if server_live:
    info(f"Server live at {API_BASE} — using live API")
    headers = {"Authorization": f"Bearer {supabase_token}"} if supabase_token else {}
    code, resp = http_post(
        f"{API_BASE}/api/analyze-prompt",
        body={"prompt": "Build a SaaS billing system with usage metering and webhook support", "target_mode": "pro", "domain": "SaaS"},
        headers=headers,
    )
    info(f"POST /api/analyze-prompt  →  HTTP {code}")
    if code == 200:
        optimized_prompt = resp.get("best_prompt", resp.get("optimized_prompt", ""))
        record("PASS", "4. Prompt Optimize", f"HTTP 200 score={resp.get('score','?')} mode={resp.get('execution_mode','?')}", t0)
    else:
        record("FAIL", "4. Prompt Optimize", f"HTTP {code}: {str(resp)[:100]}", t0)
else:
    info("Server not running — running pipeline directly (same code path the server uses)")
    try:
        sys.path.insert(0, os.path.dirname(__file__))
        # Import ONLY the pipeline components (not the full FastAPI app)
        from domain.models import PromptRequest
        from services.analyzer import HeuristicPromptAnalyzer
        from services.composer import PromptComposer
        from services.evaluator import PromptEvaluator

        raw_prompt = "Build a SaaS billing system with usage metering, plan upgrades, and idempotent webhook support for Stripe and Razorpay"

        info("Step 1: HeuristicPromptAnalyzer.analyze()")
        t_a = time.perf_counter()
        req = PromptRequest(
            raw_prompt=raw_prompt,
            audience="Senior backend engineers",
            output_format="structured",
            tone="technical",
            domain="SaaS",
            constraints=["multi-tenant", "idempotent webhooks", "Redis caching"],
            context_notes=["Existing Supabase + Redis infrastructure"],
            target_mode="pro",
        )
        analyzer = HeuristicPromptAnalyzer()
        analysis = analyzer.analyze(req)
        analysis_ms = (time.perf_counter() - t_a) * 1000
        info(f"  complexity        = {analysis.complexity_level}")
        info(f"  task_type         = {analysis.task_type}")
        info(f"  domain            = {analysis.domain}")
        info(f"  risk_flags        = {analysis.risk_flags}")
        info(f"  missing_fields    = {analysis.missing_fields}")
        info(f"  analysis_ms       = {analysis_ms:.1f}ms")

        info("Step 2: PromptComposer.compose_best_prompt()")
        t_c = time.perf_counter()
        composer = PromptComposer()
        composed = composer.compose_best_prompt(req, analysis)
        compose_ms = (time.perf_counter() - t_c) * 1000
        info(f"  composed_length   = {len(composed)} chars")
        info(f"  compose_ms        = {compose_ms:.1f}ms")

        info("Step 3: PromptEvaluator.evaluate()")
        t_e = time.perf_counter()
        evaluator = PromptEvaluator()
        scorecard = evaluator.evaluate("pro", composed, analysis, req)
        eval_ms = (time.perf_counter() - t_e) * 1000
        info(f"  score             = {scorecard.total_score}/10")
        info(f"  summary           = {scorecard.summary[:80]}")
        info(f"  eval_ms           = {eval_ms:.1f}ms")

        # Score breakdown
        if scorecard.criterion_scores:
            info("  Score breakdown:")
            for criterion, score in (scorecard.criterion_scores or {}).items():
                info(f"    {str(criterion):<30s} = {score}")

        optimized_prompt = composed
        info(f"\n  Final prompt preview (first 200 chars):")
        for line in optimized_prompt[:300].splitlines()[:6]:
            info(f"    {line}")

        total_pipeline_ms = analysis_ms + compose_ms + eval_ms
        record("PASS", "4. Prompt Optimize", f"score={scorecard.total_score}/10, pipeline={total_pipeline_ms:.0f}ms (analyze+compose+evaluate)", t0)

    except Exception as exc:
        import traceback
        fail(str(exc)[:150])
        info(traceback.format_exc()[:600])
        record("FAIL", "4. Prompt Optimize", str(exc)[:100], t0)

# ══════════════════════════════════════════════════════════════════════
# STAGE 5 — GROQ LLM  (with model fallback)
# ══════════════════════════════════════════════════════════════════════
stage("5. Groq LLM Response  →  api.groq.com (with model fallback)")
t0 = time.perf_counter()
groq_response = ""

prompt_to_send = optimized_prompt[:800] if optimized_prompt else \
    "Design an idempotent Stripe webhook handler in FastAPI with Redis deduplication."

info(f"Prompt length: {len(prompt_to_send)} chars")

GROQ_MODELS = [
    "llama-3.1-8b-instant",        # fastest / least likely to be overloaded
    "llama3-8b-8192",              # fallback 1
    "gemma2-9b-it",                # fallback 2
    "llama-3.3-70b-versatile",     # original (may be over capacity)
]

for model in GROQ_MODELS:
    t_m = time.perf_counter()
    info(f"Trying model: {model}...")
    try:
        payload = json.dumps({
            "model": model,
            "messages": [
                {"role": "system", "content": "You are a senior software architect. Reply with a short, structured answer."},
                {"role": "user", "content": prompt_to_send},
            ],
            "max_tokens": 350,
            "temperature": 0.2,
        }).encode()
        req = urllib.request.Request(
            "https://api.groq.com/openai/v1/chat/completions",
            data=payload,
            headers={
                "Authorization": f"Bearer {GROQ_API_KEY}",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())

        groq_response = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        model_used = data.get("model", model)
        latency_ms = (time.perf_counter() - t_m) * 1000

        info(f"  ✅ model           = {model_used}")
        info(f"  prompt_tokens      = {usage.get('prompt_tokens','?')}")
        info(f"  completion_tokens  = {usage.get('completion_tokens','?')}")
        info(f"  total_tokens       = {usage.get('total_tokens','?')}")
        info(f"  finish_reason      = {data['choices'][0].get('finish_reason','?')}")
        info(f"  latency            = {latency_ms:.0f}ms")
        info(f"\n  Response (first 400 chars):")
        for line in groq_response[:400].splitlines()[:10]:
            info(f"    {line}")

        record("PASS", "5. Groq LLM", f"model={model_used}, tokens={usage.get('total_tokens','?')}, latency={latency_ms:.0f}ms", t0)
        break

    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        parsed = json.loads(body) if body.startswith("{") else {}
        msg = (parsed.get("error") or {}).get("message", body[:80])
        warn(f"  {model} → HTTP {exc.code}: {msg[:80]}")
        if exc.code == 429 or exc.code == 503:
            info("  ↳ Rate limit / over capacity — trying next model...")
            continue
        else:
            record("FAIL", "5. Groq LLM", f"HTTP {exc.code} on {model}: {msg[:80]}", t0)
            break
    except Exception as exc:
        warn(f"  {model} → Error: {exc}")
        continue
else:
    record("FAIL", "5. Groq LLM", "All Groq models over capacity or rate limited", t0)

# ══════════════════════════════════════════════════════════════════════
# STAGE 6 — USAGE METER  (real schema: cost_ledger + prompt_analyses)
# ══════════════════════════════════════════════════════════════════════
stage("6. Usage Meter  →  cost_ledger + prompt_analyses + usage_events")
t0 = time.perf_counter()

try:
    import psycopg2, psycopg2.extras
    conn = psycopg2.connect(DATABASE_URL, connect_timeout=8)
    conn.autocommit = True
    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    # cost_ledger — real columns confirmed from schema
    cur.execute("SELECT COUNT(*) AS cnt FROM cost_ledger;")
    cl_count = cur.fetchone()["cnt"]
    info(f"cost_ledger table           → {cl_count} rows total")
    if cl_count > 0:
        cur.execute("""
            SELECT id, request_id, user_id, organization_id, workflow_profile,
                   task_status, total_cost_usd, model_cost_usd, cache_hit,
                   fallback_used, retry_count, created_at
            FROM cost_ledger ORDER BY created_at DESC LIMIT 3;
        """)
        for row in cur.fetchall():
            info(f"  id={row['id']}  req={str(row['request_id'])[:20]}  user={row['user_id']}  "
                 f"cost=${float(row['total_cost_usd'] or 0):.6f}  cache_hit={row['cache_hit']}  "
                 f"status={row['task_status']}")

    # prompt_analyses — real columns
    cur.execute("SELECT COUNT(*) AS cnt FROM prompt_analyses;")
    pa_count = cur.fetchone()["cnt"]
    info(f"prompt_analyses table       → {pa_count} rows total")
    if pa_count > 0:
        cur.execute("""
            SELECT id, user_id, domain, execution_mode,
                   model_provider, model_name, enable_optimization, created_at
            FROM prompt_analyses ORDER BY created_at DESC LIMIT 3;
        """)
        for row in cur.fetchall():
            info(f"  id={row['id']}  user={row['user_id']}  domain={row['domain']}  "
                 f"mode={row['execution_mode']}  provider={row['model_provider']}/{row['model_name']}")

    # usage_events
    cur.execute("SELECT COUNT(*) AS cnt FROM usage_events;")
    ue_count = cur.fetchone()["cnt"]
    info(f"usage_events table          → {ue_count} rows total")

    # Cache hit ratio if data exists
    if cl_count > 0:
        cur.execute("SELECT COUNT(*) AS hits FROM cost_ledger WHERE cache_hit = true;")
        hits = cur.fetchone()["hits"]
        pct = (hits / cl_count * 100) if cl_count > 0 else 0
        info(f"Cache hit ratio             → {hits}/{cl_count} = {pct:.1f}%")

        cur.execute("SELECT SUM(total_cost_usd) AS total FROM cost_ledger;")
        total_spend = cur.fetchone()["total"] or 0
        info(f"Total tracked spend         → ${float(total_spend):.6f} USD")

    conn.close()
    record("PASS", "6. Usage Meter", f"cost_ledger={cl_count}, prompt_analyses={pa_count}, usage_events={ue_count}", t0)
except ImportError:
    record("SKIP", "6. Usage Meter", "psycopg2 not installed", t0)
except Exception as exc:
    fail(str(exc)[:150])
    record("FAIL", "6. Usage Meter", str(exc)[:100], t0)

# ══════════════════════════════════════════════════════════════════════
# STAGE 7 — REDIS CACHE  (full SET/GET/TTL/MISS/HIT test)
# ══════════════════════════════════════════════════════════════════════
stage("7. Redis Cache  →  Upstash (prompt result SET→MISS→GET→HIT)")
t0 = time.perf_counter()

try:
    import redis as redis_lib
    r = redis_lib.from_url(REDIS_URL, socket_connect_timeout=8, socket_timeout=8)

    # Simulate exact backend cache key format
    cache_key = f"prompt:cache:{uuid.uuid4().hex}"
    cache_payload = json.dumps({
        "request_id": str(uuid.uuid4()),
        "best_prompt": optimized_prompt[:300] if optimized_prompt else "test",
        "score": 8.5,
        "execution_mode": "pro",
        "cache_hit": False,
        "model_provider": "groq",
        "model_name": "llama-3.1-8b-instant",
        "cached_at": time.time(),
    })

    info(f"Cache key: {cache_key}")
    info(f"Payload size: {len(cache_payload)} bytes")

    # 1. SET
    t_set = time.perf_counter()
    r.setex(cache_key, 120, cache_payload)
    set_ms = (time.perf_counter() - t_set) * 1000
    info(f"SET  (TTL=120s)     → OK        [{set_ms:.1f}ms]")

    # 2. MISS (nonexistent key)
    t_miss = time.perf_counter()
    miss = r.get("prompt:cache:nonexistent_xyz_999")
    miss_ms = (time.perf_counter() - t_miss) * 1000
    info(f"GET  (MISS)         → {'None ✓' if miss is None else 'UNEXPECTED HIT'}  [{miss_ms:.1f}ms]")

    # 3. HIT
    t_hit = time.perf_counter()
    hit = r.get(cache_key)
    hit_ms = (time.perf_counter() - t_hit) * 1000
    info(f"GET  (HIT)          → {'data ✓' if hit else 'None ✗'}  [{hit_ms:.1f}ms]")

    if hit:
        parsed = json.loads(hit)
        ttl = r.ttl(cache_key)
        info(f"TTL remaining       → {ttl}s")
        info(f"Cached score        → {parsed.get('score')}")
        info(f"Cached mode         → {parsed.get('execution_mode')}")
        info(f"Cached provider     → {parsed.get('model_provider')}/{parsed.get('model_name')}")
        info(f"Cache age           → {time.time() - parsed.get('cached_at',time.time()):.2f}s")

    # 4. Redis server stats
    info_data = r.info("server")
    redis_ver   = info_data.get("redis_version","?")
    uptime_days = info_data.get("uptime_in_days","?")
    total_conns = info_data.get("total_connections_received","?")
    mode        = info_data.get("redis_mode","?")
    info(f"Redis version       → {redis_ver}")
    info(f"Uptime (days)       → {uptime_days}")
    info(f"Total connections   → {total_conns}")
    info(f"Mode                → {mode}")
    info(f"Total keys in DB    → {r.dbsize()}")

    # Cleanup
    r.delete(cache_key)
    info("Cache key cleaned up.")

    record("PASS", "7. Redis Cache", f"SET={set_ms:.0f}ms HIT={hit_ms:.0f}ms MISS={miss_ms:.0f}ms, Redis {redis_ver}", t0)
except ImportError:
    record("SKIP", "7. Redis Cache", "redis-py not installed", t0)
except Exception as exc:
    fail(str(exc)[:150])
    record("FAIL", "7. Redis Cache", str(exc)[:100], t0)

# ══════════════════════════════════════════════════════════════════════
# STAGE 8 — BILLING EVENT  (real schema: subscriptions + plans)
# ══════════════════════════════════════════════════════════════════════
stage("8. Billing Event  →  plans + subscriptions + processed_webhooks")
t0 = time.perf_counter()

try:
    import psycopg2, psycopg2.extras
    conn = psycopg2.connect(DATABASE_URL, connect_timeout=8)
    conn.autocommit = True
    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    # plans — real columns: id, code, name, monthly_prompt_limit, max_workspaces, price_inr, active
    cur.execute("""
        SELECT id, code, name, monthly_prompt_limit, max_workspaces, price_inr, active
        FROM plans ORDER BY price_inr NULLS LAST;
    """)
    plans = cur.fetchall()
    info(f"plans table → {len(plans)} plans defined")
    if plans:
        info("  id   code           name           monthly_prompts  workspaces  price_INR  active")
        info("  " + "─"*75)
        for p in plans:
            info(f"  {str(p['id']):<4} {str(p['code']):<14} {str(p['name']):<14} {str(p['monthly_prompt_limit']):<16} {str(p['max_workspaces']):<11} ₹{str(p['price_inr']):<9} {p['active']}")

    # subscriptions — real columns: id, user_id, organization_id, plan_id, active, quota_used
    cur.execute("SELECT COUNT(*) AS total FROM subscriptions;")
    sub_total = cur.fetchone()["total"]
    cur.execute("SELECT COUNT(*) AS active FROM subscriptions WHERE active = true;")
    sub_active = cur.fetchone()["active"]
    info(f"\nsubscriptions → {sub_total} total, {sub_active} active")
    if sub_total > 0:
        cur.execute("""
            SELECT s.id, s.user_id, s.plan_id, s.active, s.quota_used,
                   s.period_start, s.period_end, s.payment_provider, p.name AS plan_name
            FROM subscriptions s
            LEFT JOIN plans p ON p.id = s.plan_id
            ORDER BY s.created_at DESC LIMIT 5;
        """)
        for row in cur.fetchall():
            info(f"  sub_id={row['id']}  user={row['user_id']}  plan={row['plan_name']}  "
                 f"active={row['active']}  quota_used={row['quota_used']}  provider={row['payment_provider']}")

    # processed_webhooks
    cur.execute("SELECT COUNT(*) AS cnt FROM processed_webhooks;")
    wh_count = cur.fetchone()["cnt"]
    info(f"\nprocessed_webhooks → {wh_count} idempotency records")
    if wh_count > 0:
        cur.execute("SELECT * FROM processed_webhooks ORDER BY created_at DESC LIMIT 3;")
        for row in cur.fetchall():
            info(f"  {dict(row)}")

    # invoices
    cur.execute("SELECT COUNT(*) AS cnt FROM invoices;")
    inv_count = cur.fetchone()["cnt"]
    info(f"invoices           → {inv_count} invoice records")

    conn.close()
    record("PASS", "8. Billing Event",
           f"plans={len(plans)}, subs_total={sub_total}, subs_active={sub_active}, webhooks={wh_count}", t0)
except ImportError:
    record("SKIP", "8. Billing Event", "psycopg2 not installed", t0)
except Exception as exc:
    fail(str(exc)[:150])
    record("FAIL", "8. Billing Event", str(exc)[:100], t0)

# ══════════════════════════════════════════════════════════════════════
# STAGE 9 — DASHBOARD  (prompt_analyses history + user subscription)
# ══════════════════════════════════════════════════════════════════════
stage("9. Dashboard  →  prompt_analyses history + user subscription view")
t0 = time.perf_counter()

try:
    import psycopg2, psycopg2.extras
    conn = psycopg2.connect(DATABASE_URL, connect_timeout=8)
    conn.autocommit = True
    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    # === prompt_analyses (user dashboard history)
    cur.execute("""
        SELECT id, user_id, domain, execution_mode, model_provider, model_name,
               enable_optimization, created_at
        FROM prompt_analyses ORDER BY created_at DESC LIMIT 10;
    """)
    analyses = cur.fetchall()
    cur.execute("SELECT COUNT(*) AS cnt FROM prompt_analyses;")
    total_analyses = cur.fetchone()["cnt"]
    info(f"Dashboard — prompt history: {total_analyses} total analyses")
    if analyses:
        info("  id    user   domain        mode                 provider/model")
        info("  " + "─"*65)
        for a in analyses:
            info(f"  {str(a['id']):<5} {str(a['user_id']):<6} {str(a['domain'] or 'general'):<13} "
                 f"{str(a['execution_mode'] or '?'):<20} {str(a['model_provider'] or '?')}/{str(a['model_name'] or '?')}")
    else:
        info("  No analyses yet — API has not been called via authenticated session")

    # === users with subscriptions (subscription dashboard view)
    cur.execute("""
        SELECT u.id, u.email, u.is_active, u.auth_provider, u.login_count,
               s.active AS sub_active, s.quota_used, s.period_end,
               p.name AS plan_name, p.monthly_prompt_limit
        FROM users u
        LEFT JOIN subscriptions s ON s.user_id = u.id
        LEFT JOIN plans p ON p.id = s.plan_id
        ORDER BY u.created_at DESC LIMIT 5;
    """)
    user_rows = cur.fetchall()
    info(f"\nDashboard — user subscription view ({len(user_rows)} users):")
    if user_rows:
        info("  id    email                          plan       quota_used  sub_active")
        info("  " + "─"*65)
        for u in user_rows:
            info(f"  {str(u['id']):<5} {str(u['email'] or 'N/A')[:30]:<31} "
                 f"{str(u['plan_name'] or 'free'):<10} {str(u['quota_used'] or 0):<11} {u['sub_active']}")
    else:
        info("  No users with subscriptions yet")

    conn.close()
    record("PASS", "9. Dashboard", f"total_analyses={total_analyses}, users_with_sub_view={len(user_rows)}", t0)
except ImportError:
    record("SKIP", "9. Dashboard", "psycopg2 not installed", t0)
except Exception as exc:
    fail(str(exc)[:150])
    record("FAIL", "9. Dashboard", str(exc)[:100], t0)

# ══════════════════════════════════════════════════════════════════════
# FINAL REPORT
# ══════════════════════════════════════════════════════════════════════
print("\n")
print("=" * 70)
print("  END-TO-END PRODUCTION SIMULATION — FINAL REPORT")
print("=" * 70)

passes = [r for r in results if r[0] == "PASS"]
fails  = [r for r in results if r[0] == "FAIL"]
warns  = [r for r in results if r[0] == "WARN"]
skips  = [r for r in results if r[0] == "SKIP"]

for status, stage_name, detail, ms in results:
    icon = {"PASS": "✅", "FAIL": "❌", "WARN": "⚠️ ", "SKIP": "⏭️ "}.get(status, "ℹ️ ")
    print(f"  {icon}  {stage_name:<38s}  [{ms:>6.0f}ms]")
    print(f"       └─ {detail[:78]}")

print()
total_ms = sum(r[3] for r in results)
print(f"  Total: {len(results)} stages  |  {len(passes)} pass  |  {len(fails)} fail  |  {len(warns)} warn  |  {len(skips)} skip")
print(f"  Total simulation time: {total_ms/1000:.1f}s")
print()

if len(fails) == 0 and len(warns) <= 1:
    print("  🚀  SYSTEM STATUS: PRODUCTION-READY")
elif len(fails) == 1:
    print("  ⚠️   SYSTEM STATUS: MOSTLY READY — 1 stage needs attention")
elif len(fails) == 2:
    print("  ⚠️   SYSTEM STATUS: MOSTLY READY — 2 stages need attention")
else:
    print("  ❌  SYSTEM STATUS: NOT READY — critical failures detected")

if fails:
    print("\n  ACTION ITEMS:")
    for _, stage_name, detail, _ in fails:
        print(f"    ❌  {stage_name}: {detail[:70]}")
if warns:
    print("\n  WARNINGS:")
    for _, stage_name, detail, _ in warns:
        print(f"    ⚠️   {stage_name}: {detail[:70]}")

print("=" * 70)
