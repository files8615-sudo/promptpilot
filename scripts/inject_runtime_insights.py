import re

with open('api.py', 'r', encoding='utf-8') as f:
    content = f.read()

marker = 'app.include_router(governance.router, prefix="/api")'

insert = '''

# ── P1: Real-Time Event Gateway ──────────────────────────────────────────────
try:
    from routers.events_gateway import router as _events_router
    app.include_router(_events_router)
    logger.info("Real-time event gateway registered at /ws/events")
except Exception as _eg_exc:
    logger.warning("Event gateway failed to load: %s", _eg_exc)

# ── P2: Enterprise Audit + Consistency Violation endpoints ────────────────────
try:
    from routers.audit import router as _audit_router
    app.include_router(_audit_router)
    logger.info("Enterprise audit router registered at /api/audit/*")
except Exception as _ar_exc:
    logger.warning("Audit router failed to load: %s", _ar_exc)

# ── P2: Response Schema Validation Middleware ─────────────────────────────────
try:
    from middleware.response_schema import ResponseSchemaMiddleware
    app.add_middleware(ResponseSchemaMiddleware)
    logger.info("ResponseSchemaMiddleware active -- all /analyze-prompt responses validated")
except Exception as _rsm_exc:
    logger.warning("ResponseSchemaMiddleware failed to load: %s", _rsm_exc)

# ── Runtime Insights Dashboard API ───────────────────────────────────────────
try:
    from routers.runtime_insights import router as _runtime_insights_router
    app.include_router(_runtime_insights_router)
    logger.info("Runtime Insights dashboard registered at /api/runtime/*")
except Exception as _ri_exc:
    logger.warning("Runtime insights router failed to load: %s", _ri_exc)
'''

if 'runtime_insights' in content:
    print('ALREADY PRESENT: runtime_insights router already in api.py')
elif marker not in content:
    print('MARKER NOT FOUND in api.py')
else:
    idx = content.index(marker) + len(marker)
    content = content[:idx] + insert + content[idx:]
    # Remove any stray floating except blocks from previous corruption
    content = re.sub(
        r'\nexcept Exception as _rsm_exc:\n    logger\.warning\("ResponseSchemaMiddleware failed to load: %s", _rsm_exc\)\n',
        '\n', content
    )
    with open('api.py', 'w', encoding='utf-8') as f:
        f.write(content)
    print('DONE: runtime_insights router injected successfully')
