"""
Production API Key Tester
Tests: Supabase, Redis/Upstash, Groq, OpenAI, Anthropic, Gemini, PostgreSQL DB
Skips: Razorpay, Stripe, Sentry (as requested)
"""

import os
import sys
import time
import json
import io

# Force UTF-8 stdout on Windows
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# ── Load .env.production ────────────────────────────────────────────────────
ENV_FILE = os.path.join(os.path.dirname(__file__), ".env.production")
env = {}
with open(ENV_FILE, encoding="utf-8", errors="replace") as f:
    for line in f:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip()

def e(key):
    return env.get(key, "")

# ── Result Tracker ──────────────────────────────────────────────────────────
results = []

def ok(name, detail=""):
    results.append(("[PASS]", name, detail))
    print("  [PASS]  " + name + (" -- " + detail if detail else ""))

def fail(name, detail=""):
    results.append(("[FAIL]", name, detail))
    print("  [FAIL]  " + name + (" -- " + detail if detail else ""))

def warn(name, detail=""):
    results.append(("[WARN]", name, detail))
    print("  [WARN]  " + name + (" -- " + detail if detail else ""))

# ════════════════════════════════════════════════════════════════════════════
print()
print("=" * 60)
print("  PRODUCTION KEY TEST -- 2026-06-23")
print("=" * 60)

# ── 1. PostgreSQL / Supabase DB ─────────────────────────────────────────────
print("\n[1] PostgreSQL Database (Supabase Pooler)")
try:
    import psycopg2
    db_url = e("DATABASE_URL").replace("postgresql://", "")
    # Parse connection string
    conn = psycopg2.connect(e("DATABASE_URL"), connect_timeout=8)
    cur = conn.cursor()
    cur.execute("SELECT version();")
    version = cur.fetchone()[0]
    conn.close()
    ok("DATABASE_URL", version[:55])
except ImportError:
    warn("DATABASE_URL", "psycopg2 not installed — trying asyncpg fallback")
    try:
        import subprocess
        result = subprocess.run(
            [sys.executable, "-c",
             f"import asyncpg, asyncio; asyncio.run(asyncpg.connect('{e('DATABASE_URL')}', timeout=8))"],
            capture_output=True, text=True, timeout=12
        )
        if result.returncode == 0:
            ok("DATABASE_URL", "asyncpg connection successful")
        else:
            fail("DATABASE_URL", result.stderr.strip()[:80])
    except Exception as ex:
        fail("DATABASE_URL", str(ex)[:80])
except Exception as ex:
    fail("DATABASE_URL", str(ex)[:100])

# ── 2. Supabase REST API ─────────────────────────────────────────────────────
print("\n[2] Supabase REST API")
try:
    import urllib.request
    supabase_url = e("SUPABASE_URL")
    anon_key = e("SUPABASE_ANON_KEY")
    req = urllib.request.Request(
        f"{supabase_url}/rest/v1/",
        headers={
            "apikey": anon_key,
            "Authorization": f"Bearer {anon_key}",
        }
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        status = resp.status
        if status == 200:
            ok("SUPABASE_URL + SUPABASE_ANON_KEY", f"HTTP {status} — REST API reachable")
        else:
            warn("SUPABASE_URL + SUPABASE_ANON_KEY", f"HTTP {status}")
except Exception as ex:
    msg = str(ex)
    # 404 is still a valid response — means the API is alive
    if "404" in msg or "HTTP Error 404" in msg:
        ok("SUPABASE_URL + SUPABASE_ANON_KEY", "HTTP 404 on root = API is live (expected)")
    elif "401" in msg or "403" in msg:
        fail("SUPABASE_URL + SUPABASE_ANON_KEY", f"Auth rejected: {msg[:80]}")
    else:
        fail("SUPABASE_URL + SUPABASE_ANON_KEY", msg[:100])

# ── 3. Redis / Upstash ───────────────────────────────────────────────────────
print("\n[3] Redis / Upstash")
try:
    import redis as redis_lib
    r = redis_lib.from_url(e("REDIS_URL"), socket_connect_timeout=8, socket_timeout=8)
    pong = r.ping()
    info = r.info("server")
    version = info.get("redis_version", "unknown")
    ok("REDIS_URL", f"PONG received — Redis {version}")
except ImportError:
    warn("REDIS_URL", "redis-py not installed, trying raw socket test")
    try:
        import ssl, socket
        url = e("REDIS_URL")  # rediss://default:password@host:port
        # Parse host/port
        host_part = url.split("@")[1]
        host, port = host_part.rsplit(":", 1)
        ctx = ssl.create_default_context()
        with socket.create_connection((host, int(port)), timeout=8) as s:
            with ctx.wrap_socket(s, server_hostname=host) as ss:
                ok("REDIS_URL", f"TLS connection to {host}:{port} successful")
    except Exception as ex2:
        fail("REDIS_URL", str(ex2)[:100])
except Exception as ex:
    fail("REDIS_URL", str(ex)[:100])

# ── 4. Groq ──────────────────────────────────────────────────────────────────
print("\n[4] Groq API")
try:
    import urllib.request, json as json_lib
    payload = json_lib.dumps({
        "model": e("GROQ_MODEL") or "llama-3.3-70b-versatile",
        "messages": [{"role": "user", "content": "Reply with exactly: GROQ_OK"}],
        "max_tokens": 10,
        "temperature": 0
    }).encode()
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=payload,
        headers={
            "Authorization": "Bearer " + e("GROQ_API_KEY"),
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json",
            "Accept-Language": "en-US,en;q=0.9",
        },
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json_lib.loads(resp.read())
        reply = data["choices"][0]["message"]["content"].strip()
        model_used = data["model"]
        tokens = data["usage"]["total_tokens"]
        ok("GROQ_API_KEY", "Reply='" + reply + "' | Model=" + model_used + " | Tokens=" + str(tokens))
except Exception as ex:
    fail("GROQ_API_KEY", str(ex)[:120])

# ── 5. OpenAI ────────────────────────────────────────────────────────────────
print("\n[5] OpenAI API")
try:
    import urllib.request, json as json_lib
    payload = json_lib.dumps({
        "model": "gpt-4o-mini",  # Use cheap model for key validation
        "messages": [{"role": "user", "content": "Reply with exactly: OPENAI_OK"}],
        "max_tokens": 10,
        "temperature": 0
    }).encode()
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=payload,
        headers={
            "Authorization": f"Bearer {e('OPENAI_API_KEY')}",
            "Content-Type": "application/json",
        },
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json_lib.loads(resp.read())
        reply = data["choices"][0]["message"]["content"].strip()
        model_used = data["model"]
        tokens = data["usage"]["total_tokens"]
        ok("OPENAI_API_KEY", f"Reply='{reply}' | Model={model_used} | Tokens={tokens}")
except Exception as ex:
    msg = str(ex)
    if "401" in msg:
        fail("OPENAI_API_KEY", "Invalid key (HTTP 401)")
    elif "429" in msg:
        warn("OPENAI_API_KEY", "Rate limited (key is valid but quota hit)")
    elif "insufficient_quota" in msg:
        warn("OPENAI_API_KEY", "Key valid but quota exhausted")
    else:
        fail("OPENAI_API_KEY", msg[:120])

# ── 6. Anthropic ─────────────────────────────────────────────────────────────
print("\n[6] Anthropic Claude API")
try:
    import urllib.request, json as json_lib
    payload = json_lib.dumps({
        "model": "claude-3-haiku-20240307",  # Cheapest Claude model for key test
        "max_tokens": 10,
        "messages": [{"role": "user", "content": "Reply with exactly: ANTHROPIC_OK"}]
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=payload,
        headers={
            "x-api-key": e("ANTHROPIC_API_KEY"),
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json_lib.loads(resp.read())
        reply = data["content"][0]["text"].strip()
        model_used = data["model"]
        ok("ANTHROPIC_API_KEY", f"Reply='{reply}' | Model={model_used}")
except Exception as ex:
    msg = str(ex)
    if "401" in msg or "authentication" in msg.lower():
        fail("ANTHROPIC_API_KEY", "Invalid key (HTTP 401)")
    elif "429" in msg:
        warn("ANTHROPIC_API_KEY", "Rate limited (key valid)")
    else:
        fail("ANTHROPIC_API_KEY", msg[:120])

# ── 7. Gemini (Google AI) ────────────────────────────────────────────────────
print("\n[7] Gemini / Google AI API")
try:
    import urllib.request, json as json_lib
    gemini_key = e("GEMINI_API_KEY")
    # Try models in order of preference (confirmed working first)
    for gemini_model in ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]:
        try:
            payload = json_lib.dumps({
                "contents": [{"parts": [{"text": "Reply with exactly: GEMINI_OK"}]}],
                "generationConfig": {"maxOutputTokens": 10, "temperature": 0}
            }).encode()
            url = "https://generativelanguage.googleapis.com/v1beta/models/" + gemini_model + ":generateContent?key=" + gemini_key
            req = urllib.request.Request(
                url, data=payload,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json_lib.loads(resp.read())
                reply = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                ok("GEMINI_API_KEY", "Reply='" + reply[:20] + "' | Model=" + gemini_model)
                break
        except Exception as model_ex:
            msg = str(model_ex)
            if "400" in msg and "INVALID" in msg.upper():
                fail("GEMINI_API_KEY", "API key not valid — get a new key from aistudio.google.com/app/apikey")
                break
            # 404 = model not available, try next
            continue
    else:
        fail("GEMINI_API_KEY", "No working model found — check key at aistudio.google.com")
except Exception as ex:
    fail("GEMINI_API_KEY", str(ex)[:120])

# ── 8. Supabase JWT Secret Validation ───────────────────────────────────────
print("\n[8] Supabase JWT Secret (format check)")
try:
    import base64
    jwt_secret = e("SUPABASE_JWT_SECRET")
    # Supabase JWT secret should be base64 (they store it as base64url)
    decoded = base64.b64decode(jwt_secret + "==")
    bits = len(decoded) * 8
    if bits >= 256:
        ok("SUPABASE_JWT_SECRET", f"{bits}-bit key (valid for HS256/HS512)")
    else:
        warn("SUPABASE_JWT_SECRET", f"Only {bits} bits — should be >= 256 bits")
except Exception as ex:
    fail("SUPABASE_JWT_SECRET", str(ex)[:80])

# ── SUMMARY ──────────────────────────────────────────────────────────────────
print()
print("=" * 60)
print("  RESULTS SUMMARY")
print("=" * 60)
passes = sum(1 for r in results if "PASS" in r[0])
fails  = sum(1 for r in results if "FAIL" in r[0])
warns  = sum(1 for r in results if "WARN" in r[0])
for status, name, detail in results:
    line = "  " + status + "  " + name
    if detail:
        line += "\n           |-- " + detail
    print(line)
print()
print("  Total: {} checks  |  {} pass  |  {} fail  |  {} warn".format(
    len(results), passes, fails, warns))
print("=" * 60)
print()
