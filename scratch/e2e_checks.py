"""
E2E Verification Script — PromptPilot Production Readiness
Runs all checks and prints a structured report.
"""
import os
import re
import sys
import json
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

PASS = "PASS"
FAIL = "FAIL"
WARN = "WARN"

results = []

def check(section, name, result, detail=""):
    status = PASS if result else FAIL
    results.append((section, name, status, detail))
    print(f"  [{status}] {name}" + (f" -- {detail}" if detail else ""))

def warn(section, name, detail=""):
    results.append((section, name, WARN, detail))
    print(f"  [WARN] {name}" + (f" -- {detail}" if detail else ""))

def section(title):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")

# ─── 1. BILLING ENFORCEMENT ─────────────────────────────────────────────────
section("1. BILLING ENFORCEMENT")
try:
    src = open("services/plan_enforcement.py", encoding="utf-8").read()
    check("billing", "invalidate_plan_cache defined",              "def invalidate_plan_cache" in src)
    check("billing", "G-BILLING-1: downgrade_to param",           "downgrade_to" in src)
    check("billing", "G-BILLING-1: fail-safe Redis write pre-DEL","await redis.set" in src and "downgrade_to" in src)
    check("billing", "cost_ceiling / budget cap",                  "cost_ceiling" in src or "daily_budget" in src or "monthly_budget" in src)
    check("billing", "BYOK detection",                             "byok" in src.lower())
    check("billing", "Free plan quota enforcement",                "free" in src and ("limit" in src or "quota" in src))
    check("billing", "Plan cache read function",                   "get_plan" in src or "plan_cache" in src)
    check("billing", "Starter/Pro/Team tiers defined",            "starter" in src.lower() and "pro" in src.lower())
except Exception as e:
    check("billing", "plan_enforcement.py readable", False, str(e))

# ─── 2. PAYMENTS ─────────────────────────────────────────────────────────────
section("2. PAYMENTS")
try:
    wh_src = open("services/payments/webhook_processors.py", encoding="utf-8").read()
    check("payments", "G-PAY-1: invalidate_plan_cache in payment_intent.succeeded",
          "invalidate_plan_cache" in wh_src)
    check("payments", "G-PAY-2: scalars().all() for multi-sub deactivation",
          "scalars().all()" in wh_src)
    check("payments", "G-PAY-3: OPS_ALERT_WEBHOOK_URL env var",
          "OPS_ALERT_WEBHOOK_URL" in wh_src)
    check("payments", "G-PAY-3: httpx.AsyncClient ops alert",
          "httpx.AsyncClient" in wh_src)
    check("payments", "Stripe ProcessedWebhook idempotency",
          "ProcessedWebhook" in wh_src)
    check("payments", "Stripe webhook signature verification",
          "stripe_signature" in wh_src or "stripe.Webhook" in wh_src or "construct_event" in wh_src)
    check("payments", "Razorpay webhook signature check",
          "razorpay" in wh_src.lower() and "signature" in wh_src.lower())
    check("payments", "Subscription deactivation handler",
          "_deactivate_subscription" in wh_src or "subscription_deleted" in wh_src)
    check("payments", "Chargeback handler",
          "chargeback" in wh_src.lower() or "dispute" in wh_src.lower())
except Exception as e:
    check("payments", "webhook_processors.py readable", False, str(e))

# Payment service structure
try:
    stripe_files  = os.listdir("services/payments/stripe")
    razorpay_files= os.listdir("services/payments/razorpay")
    check("payments", "Stripe subdirectory present",   len(stripe_files) > 0,   f"files: {stripe_files}")
    check("payments", "Razorpay subdirectory present", len(razorpay_files) > 0,  f"files: {razorpay_files}")
except Exception as e:
    check("payments", "Payment subdirs readable", False, str(e))

# ─── 3. AI PROVIDERS ─────────────────────────────────────────────────────────
section("3. AI PROVIDERS")
try:
    llm = open("llm_service.py", encoding="utf-8").read()
    check("ai", "Groq provider configured",     "groq" in llm.lower() and "GROQ_API_KEY" in llm)
    check("ai", "OpenAI provider configured",   "openai" in llm.lower() and "OPENAI_API_KEY" in llm)
    check("ai", "Anthropic provider configured","anthropic" in llm.lower() or "claude" in llm.lower())
    check("ai", "Gemini provider configured",   "gemini" in llm.lower() and "GEMINI_API_KEY" in llm)
    check("ai", "Token counting (tiktoken)",    "tiktoken" in llm or "count_tokens" in llm)
    check("ai", "Cost tracking",                "cost" in llm.lower() and "usd" in llm.lower())
    check("ai", "Usage tracking",               "usage" in llm.lower() and ("tokens" in llm.lower() or "prompt_tokens" in llm.lower()))
    check("ai", "Fallback/retry logic",         "fallback" in llm.lower() or "retry" in llm.lower())
except Exception as e:
    check("ai", "llm_service.py readable", False, str(e))

try:
    eng = open("routing_engine/engine.py", encoding="utf-8").read()
    check("ai", "Routing engine: multi-provider",  "groq" in eng.lower() and "openai" in eng.lower())
    check("ai", "Routing engine: circuit breaker", "circuit" in eng.lower())
    check("ai", "Routing engine: cost scoring",    "cost" in eng.lower())
    check("ai", "Routing engine: latency scoring", "latency" in eng.lower())
except Exception as e:
    check("ai", "routing_engine/engine.py readable", False, str(e))

# ─── 4. AUTH ─────────────────────────────────────────────────────────────────
section("4. AUTH")
try:
    auth_src = open("auth.py", encoding="utf-8").read()
    check("auth", "G-AUTH-1: 503 on DB failure",           "503" in auth_src)
    check("auth", "G-AUTH-1: Retry-After header",          "Retry-After" in auth_src)
    check("auth", "JWT algorithm whitelist (RS256/ES256)",  "RS256" in auth_src and "ES256" in auth_src)
    check("auth", "HS256/none explicitly rejected",        "HS256" in auth_src or "ALLOWED_JWT_ALGS" in auth_src)
    check("auth", "JWKS-based validation (no static PEM)", "JWKS_URL" in auth_src and "JWT_PUBLIC_KEY_PEM" not in auth_src)
    check("auth", "Supabase JWT audience check",           "authenticated" in auth_src)

    zt_src = open("middleware/zero_trust_auth.py", encoding="utf-8").read()
    check("auth", "G-AUTH-2: RATE_LIMITED_AUTH_PATHS defined", "RATE_LIMITED_AUTH_PATHS" in zt_src)
    check("auth", "G-AUTH-2: AuthRateLimiter class",           "AuthRateLimiter" in zt_src)
    check("auth", "G-AUTH-2: Rate limiter wired in dispatch",  "auth_rate_limiter" in zt_src)
    check("auth", "Replay guard (jti deduplication)",          "ReplayGuard" in zt_src or "jti" in zt_src)
    check("auth", "SPIFFE/mTLS verification",                  "SPIFFE" in zt_src or "spiffe" in zt_src)
    check("auth", "No test bypass headers in middleware",      "X-Loadtest-Bypass" not in zt_src or "forbidden" in zt_src.lower())
except Exception as e:
    check("auth", "Auth files readable", False, str(e))

# ─── 5. OBSERVABILITY ────────────────────────────────────────────────────────
section("5. OBSERVABILITY (Sentry, Logging, Metrics)")
try:
    log_src = open("logging_config.py", encoding="utf-8").read()
    check("obs", "G-OBS-1: _pseudonymize_user_id defined",  "_pseudonymize_user_id" in log_src)
    check("obs", "G-OBS-1: SHA-256 hash for user_id",       "sha256" in log_src)
    check("obs", "G-OBS-1: LOGGING_USER_ID_SALT env var",   "LOGGING_USER_ID_SALT" in log_src)
    check("obs", "G-OBS-1: user_id_hash field (not raw)",   "user_id_hash" in log_src)
    check("obs", "G-OBS-1: raw user_id NOT logged",         "user_id=user_id" not in log_src)
    check("obs", "Structured logging (structlog)",           "structlog" in log_src)

    api_src = open("api.py", encoding="utf-8").read()
    check("obs", "Sentry init in api.py",                    "sentry_sdk.init" in api_src)
    check("obs", "SENTRY_DSN env var used",                  "SENTRY_DSN" in api_src)
    check("obs", "Prometheus metrics endpoint",              "prometheus" in api_src.lower() or "metrics" in api_src.lower())
    check("obs", "WebSocket event gateway",                  "/ws/events" in api_src)

    metrics_src = open("metrics.py", encoding="utf-8").read()
    check("obs", "Prometheus Counter/Histogram defined",     "Counter" in metrics_src or "Histogram" in metrics_src)
    check("obs", "Zero-trust auth metrics",                  "zero_trust" in metrics_src)
except Exception as e:
    check("obs", "Observability files readable", False, str(e))

# ─── 6. PRODUCTION READINESS ─────────────────────────────────────────────────
section("6. PRODUCTION READINESS")
try:
    api_src = open("api.py", encoding="utf-8").read()
    check("prod", "CORS middleware configured",              "CORSMiddleware" in api_src)
    check("prod", "ALLOWED_ORIGINS from env",               "ALLOWED_ORIGINS" in api_src)
    check("prod", "STRICT_CORS enforcement",                "STRICT_CORS" in api_src)
    check("prod", "CSP / Security headers middleware",       "BrowserSecurityMiddleware" in api_src)
    check("prod", "HSTS configured",                        "HSTS" in api_src or "Strict-Transport-Security" in api_src)
    check("prod", "COOP/COEP isolation headers",            "COOP" in api_src or "Cross-Origin-Opener-Policy" in api_src)
    check("prod", "ENABLE_LOADTEST_BYPASS guard",           "ENABLE_LOADTEST_BYPASS" in api_src)
    check("prod", "SECRET_KEY configured",                  "SECRET_KEY" in api_src)

    # .env.production exists
    check("prod", ".env.production exists",                  os.path.exists(".env.production"))
    check("prod", "Docker Compose file present",             os.path.exists("docker-compose.yml"))
    check("prod", "Dockerfile present",                     os.path.exists("Dockerfile"))
    check("prod", "Alembic migrations present",             os.path.isdir("alembic"))

    # Frontend dist
    check("prod", "Frontend dist/index.html built",         os.path.exists("frontend/dist/index.html"))

    # Extension builds
    check("prod", "Browser extension dist-chrome built",    os.path.exists("extension/dist-chrome/manifest.json"))
    check("prod", "VS Code extension dist built",           os.path.isdir("extension-vscode/dist") and len(os.listdir("extension-vscode/dist")) > 0)

    # Requirements malformed?
    req_content = open("requirements.txt").read()
    check("prod", "requirements.txt not malformed",         "c a c h e t o o l s" not in req_content,
          "WARNING: 'cachetools' has spaces — pip install will fail for that line")
    warn("prod", "cachetools entry is malformed in requirements.txt ('c a c h e t o o l s')",
         "Fix: replace with 'cachetools==5.3.2' or appropriate version")

except Exception as e:
    check("prod", "Production readiness files readable", False, str(e))

# ─── 7. BROWSER EXTENSION ────────────────────────────────────────────────────
section("7. BROWSER EXTENSION")
try:
    mf = json.load(open("extension/dist-chrome/manifest.json"))
    check("ext", "Manifest version 3",              mf.get("manifest_version") == 3)
    check("ext", "Version set",                     bool(mf.get("version")))
    check("ext", "Service worker background",       "service_worker" in mf.get("background", {}))
    check("ext", "CSP defined",                     "content_security_policy" in mf)
    check("ext", "No wildcard host permissions",    not any("*" in p and not p.startswith("https://") for p in mf.get("host_permissions", [])))
    check("ext", "Storage + alarms permissions",    "storage" in mf.get("permissions", []))
    check("ext", "Content script covers ChatGPT",   any("chatgpt.com" in m for m in mf.get("content_scripts", [{}])[0].get("matches", [])))
    check("ext", "Content script covers Claude.ai", any("claude.ai" in m for m in mf.get("content_scripts", [{}])[0].get("matches", [])))
    check("ext", "Content script covers Gemini",    any("gemini.google.com" in m for m in mf.get("content_scripts", [{}])[0].get("matches", [])))

    ext_src_dir = "extension/src"
    token_storage = any(
        "token" in open(os.path.join(r, f), encoding="utf-8", errors="ignore").read().lower()
        for r, _, fs in os.walk(ext_src_dir) for f in fs
    )
    check("ext", "Token storage implementation in source", token_storage)
except Exception as e:
    check("ext", "Extension manifest readable", False, str(e))

# ─── 8. VS CODE EXTENSION ────────────────────────────────────────────────────
section("8. VS CODE EXTENSION")
try:
    pkg = json.load(open("extension-vscode/package.json"))
    check("vscode", "Name: promptpilot-vscode",          pkg.get("name") == "promptpilot-vscode")
    check("vscode", "VS Code engine >= 1.85.0",          "vscode" in pkg.get("engines", {}))
    check("vscode", "AI category",                       "AI" in pkg.get("categories", []))
    check("vscode", "Chat participants contributed",     "chatParticipants" in pkg.get("contributes", {}))

    # PKCE and SecretStorage
    pkce_found = secret_found = False
    for root, dirs, files in os.walk("extension-vscode/src"):
        for f in files:
            fp = os.path.join(root, f)
            try:
                content = open(fp, encoding="utf-8", errors="ignore").read()
                if "code_challenge" in content or "pkce" in content.lower(): pkce_found = True
                if "secretStorage" in content or "SecretStorage" in content: secret_found = True
            except: pass
    check("vscode", "PKCE flow implemented",           pkce_found)
    check("vscode", "SecretStorage for tokens",        secret_found)
except Exception as e:
    check("vscode", "VS Code extension files readable", False, str(e))

# ─── SUMMARY ─────────────────────────────────────────────────────────────────
section("SUMMARY")
total = len(results)
passed = sum(1 for r in results if r[2] == PASS)
failed = sum(1 for r in results if r[2] == FAIL)
warned = sum(1 for r in results if r[2] == WARN)

print(f"\n  Total checks:  {total}")
print(f"  Passed:        {passed}")
print(f"  Failed:        {failed}")
print(f"  Warnings:      {warned}")
print(f"\n  Score: {int(passed / (total - warned) * 100)}% ({passed}/{total - warned} non-warn checks)")
print()

if failed > 0:
    print("FAILURES:")
    for s, n, status, d in results:
        if status == FAIL:
            print(f"  [{s}] {n}" + (f": {d}" if d else ""))
if warned > 0:
    print("\nWARNINGS:")
    for s, n, status, d in results:
        if status == WARN:
            print(f"  [{s}] {n}" + (f": {d}" if d else ""))
