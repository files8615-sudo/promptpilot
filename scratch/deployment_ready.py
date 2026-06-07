import os, sys

checks = []

def check(name, passed, detail=''):
    status = 'PASS' if passed else 'FAIL'
    checks.append((status, name, detail))

def read(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        return f.read()

# ── ENV FILES ─────────────────────────────────────────────────────────
env_prod = read('frontend/.env.production')
check('Frontend .env.production has VITE_API_BASE_URL', 'VITE_API_BASE_URL' in env_prod)
check('Frontend prod URL is NOT localhost', 'localhost' not in env_prod)

be_prod = read('.env.production')
check('Backend prod has RAZORPAY_KEY_ID', 'RAZORPAY_KEY_ID' in be_prod)
check('Backend prod has STRIPE_SECRET_KEY', 'STRIPE_SECRET_KEY' in be_prod)
check('Backend prod has SUPABASE_URL', 'SUPABASE_URL' in be_prod)
check('Backend prod has DATABASE_URL', 'DATABASE_URL' in be_prod)
check('Backend prod has REDIS_URL', 'REDIS_URL' in be_prod)
check('Backend ENABLE_LOADTEST_BYPASS=false in prod', 'ENABLE_LOADTEST_BYPASS=false' in be_prod)

# ── GITIGNORE ─────────────────────────────────────────────────────────
gi = read('.gitignore')
check('.env in .gitignore', '.env' in gi)
check('.env.local in .gitignore', '.env.local' in gi)

# ── FRONTEND BUILD ────────────────────────────────────────────────────
check('Frontend dist/index.html exists', os.path.exists('frontend/dist/index.html'))
check('Frontend dist/assets/ exists', os.path.exists('frontend/dist/assets'))
build_files = os.listdir('frontend/dist/assets') if os.path.exists('frontend/dist/assets') else []
check('Frontend build has JS chunks', any(f.endswith('.js') for f in build_files))
check('Frontend build has CSS', any(f.endswith('.css') for f in build_files))

# ── DOCKER ────────────────────────────────────────────────────────────
check('Dockerfile exists', os.path.exists('Dockerfile'))
check('docker-compose.yml exists', os.path.exists('docker-compose.yml'))
df = read('Dockerfile')
check('Dockerfile has uvicorn/python', 'python' in df.lower() or 'uvicorn' in df.lower())

# ── FRONTEND-BACKEND CONTRACT ─────────────────────────────────────────
api_js = read('frontend/src/api.js')
check('api.js uses API_BASE_URL from config', 'API_BASE_URL' in api_js)
check('api.js uses supabase.auth.getSession', 'getSession' in api_js)
check('api.js has post/get/delete methods', 'post:' in api_js and 'get:' in api_js)

config_js = read('frontend/src/config.js')
check('config.js reads VITE_API_BASE_URL', 'VITE_API_BASE_URL' in config_js)
check('config.js has WS_BASE_URL', 'WS_BASE_URL' in config_js)

# ── KEY COMPONENTS ────────────────────────────────────────────────────
check('PrivateRoute.jsx exists', os.path.exists('frontend/src/components/PrivateRoute.jsx'))
check('AuthContext.jsx exists', os.path.exists('frontend/src/contexts/AuthContext.jsx'))
check('SubscriptionManager.jsx exists', os.path.exists('frontend/src/components/SubscriptionManager.jsx'))
check('supabaseClient.js exists', os.path.exists('frontend/src/supabaseClient.js'))

auth = read('frontend/src/contexts/AuthContext.jsx')
# Check that the mock bypass is ONLY in the DEV-gated block
dev_gated_block = auth.split('import.meta.env.DEV')[1] if 'import.meta.env.DEV' in auth else ''
check('AuthContext: mock bypass DEV-gated', 'mock-local-token' in dev_gated_block or 'mock-local-token' not in auth)
check('AuthContext: SIGNED_OUT handled', 'setUser(session?.user ?? null)' in auth)
check('AuthContext: clearAccessToken before signOut', auth.index('clearAccessToken') < auth.index('signOut'))

# ── BACKEND ROUTES ────────────────────────────────────────────────────
api_py = read('api.py')
check('api.py registers billing router', 'billing.router' in api_py)
check('api.py registers payments router', 'payments_router' in api_py)
check('api.py registers users router', 'users_router' in api_py)
check('api.py has kill-switch middleware', 'kill_switch' in api_py.lower())

# ── BILLING ROUTES ────────────────────────────────────────────────────
billing = read('routers/billing.py')
check('billing.py has /plans endpoint', "'/plans'" in billing or '"/plans"' in billing)
check('billing.py has /checkout-session endpoint', 'checkout-session' in billing)
check('billing.py has /webhook endpoint', '/webhook' in billing)
check('billing.py signature verification', '_verify_razorpay_request' in billing or '_verify_stripe_request' in billing)
check('billing.py webhook idempotency (ProcessedWebhook)', 'ProcessedWebhook' in billing)

# ── PAYMENTS ROUTES ────────────────────────────────────────────────────
pay = read('routers/payments.py')
check('payments.py has razorpay webhook', 'razorpay' in pay)
check('payments.py has stripe webhook', 'stripe' in pay)

# ── SECURITY ─────────────────────────────────────────────────────────
check('LOADTEST_BYPASS crash-guard in api.py', 'raise RuntimeError' in api_py and 'ENABLE_LOADTEST_BYPASS' in api_py)
sc = read('secure_config.py')
check('secure_config validates RAZORPAY_KEY_ID', 'RAZORPAY_KEY_ID' in sc)
check('secure_config validates STRIPE_SECRET_KEY', 'STRIPE_SECRET_KEY' in sc)
check('secure_config validates SECRET_KEY length', 'len(secret_key)' in sc)

# ── VITE PROXY ────────────────────────────────────────────────────────
vite = read('frontend/vite.config.js')
check('vite.config.js has /api proxy to :8000', "'/api'" in vite and 'localhost:8000' in vite)

# ── RESULTS ─────────────────────────────────────────────────────────
pass_count = sum(1 for s, _, _ in checks if s == 'PASS')
fail_count = sum(1 for s, _, _ in checks if s == 'FAIL')
print(f"\nDeployment Readiness: {pass_count}/{len(checks)} checks passed\n")
for status, name, detail in checks:
    icon = 'PASS' if status == 'PASS' else 'FAIL'
    print(f"  [{icon}] {name}" + (f": {detail}" if detail else ""))
print()
if fail_count == 0:
    print("RESULT: READY FOR DEPLOYMENT")
else:
    print(f"RESULT: {fail_count} ISSUE(S) NEED ATTENTION")
sys.exit(0 if fail_count == 0 else 1)
