import re, os, sys

# Extract frontend API calls
frontend_calls = set()
for root, dirs, files in os.walk('frontend/src'):
    dirs[:] = [d for d in dirs if d not in ('node_modules',)]
    for f in files:
        if f.endswith(('.js', '.jsx', '.ts', '.tsx')):
            path = os.path.join(root, f)
            with open(path, encoding='utf-8', errors='ignore') as fh:
                content = fh.read()
            # api.get/post/delete('/...')
            calls = re.findall(r"""api\.(?:get|post|delete|put)\s*\(\s*['"`]([^'"`]+)['"`]""", content)
            # raw fetch to /api, /v1, /user, /billing paths
            calls += re.findall(r"""fetch\s*\(\s*`?\s*\$\{[^}]+\}([/][^'"`\s,)]+)""", content)
            calls += re.findall(r"""fetch\s*\(\s*['"`]([/](?:api|v1|user|billing|ws)[^'"`\s]+)""", content)
            for c in calls:
                frontend_calls.add(c.split('?')[0])

# Collect all backend route definitions
backend_routes = {}
router_map = {
    '/api': ['routers/billing.py', 'routers/payments.py', 'routers/users.py',
             'routers/analytics.py', 'routers/prompts.py', 'routers/ab_tests.py'],
    '/v1': ['routers/v1_runtime.py'],
    '/api/observability': ['routers/observability.py'],
}
for prefix, files in router_map.items():
    for fpath in files:
        if os.path.exists(fpath):
            with open(fpath, encoding='utf-8', errors='ignore') as f:
                content = f.read()
            methods = re.findall(r'@router\.(?:get|post|put|delete|patch)\(["\']([^"\']+)["\']', content)
            for m in methods:
                full = prefix + m if not m.startswith('/') else prefix + m
                backend_routes[full] = fpath

print("=== FRONTEND API CALLS ===")
for c in sorted(frontend_calls):
    print(f"  {c}")

print(f"\nTotal frontend calls mapped: {len(frontend_calls)}")
print(f"Total backend routes defined: {len(backend_routes)}")

# Check critical paths exist
critical = [
    '/user/subscription', '/user/analyses', '/user/profile',
    '/api/billing/plans', '/api/billing/checkout-session',
    '/api/payments/webhook/razorpay', '/api/payments/webhook/stripe',
    '/analyze-prompt', '/v1/optimize',
]
print("\n=== CRITICAL ENDPOINT CHECK ===")
for path in critical:
    found = any(path in r or path in r.replace('/api', '') for r in list(backend_routes.keys()) + list(frontend_calls))
    status = 'OK' if found else 'MISSING'
    print(f"  {status}  {path}")
