# Frontend ↔ Backend Connectivity Report
**Generated:** 2026-05-09 | **Auditor:** Platform Integration SRE  
**Platform:** PromptPilot Enterprise AI SaaS

---

## Executive Summary

| Area | Status | Notes |
|------|--------|-------|
| API Base URL | ✅ PASS | `api.js` uses `API_BASE_URL` from `config.js` → `http://localhost:8000` |
| CORS Configuration | ✅ PASS | `CORSMiddleware` allows `localhost:5173,5174,3000` |
| JWT Propagation | ⚠️ PARTIAL | `api.js` does not attach `Authorization` header by default |
| Vite Proxy | ✅ FIXED | Removed broken `/api` rewrite stripping |
| Middleware Whitelist | ✅ FIXED | `TenantMiddleware`, `BudgetMiddleware`, `billing_kill_switch_middleware` all patched |
| WebSocket Endpoint | ✅ REGISTERED | `/ws/events` via `events_gateway.py` |
| HMR Separation | ✅ PASS | Vite HMR on port 5173, backend WS on 8000 |
| Sentry | ⚠️ OFFLINE | `SENTRY_DSN` not configured — offline mode |
| React Router v7 Flags | ⚠️ WARNING | `v7_startTransition` and `v7_relativeSplatPath` flags not set |

---

## 1. API Base URL & Environment Variables

### Config Chain
```
frontend/src/config.js
  → VITE_API_BASE_URL (env) || 'http://localhost:8000'
  → exported as API_BASE_URL

frontend/src/api.js
  → import { API_BASE_URL } from './config'
  → resolveUrl(path) = API_BASE_URL + path
```

### Required Frontend Environment Variables
| Variable | Local Value | Status |
|----------|-------------|--------|
| `VITE_API_BASE_URL` | *(not set — uses default)* | ⚠️ Set explicitly in `.env.local` |
| `VITE_SUPABASE_URL` | Must be set | Check `.env.local` |
| `VITE_SUPABASE_ANON_KEY` | Must be set | Check `.env.local` |
| `VITE_SENTRY_DSN` | Not set | Optional |
| `VITE_WS_BASE_URL` | Derived from API_BASE_URL | ✅ Auto-computed |

### Missing / Recommended Additions to `.env.local`
```env
VITE_API_BASE_URL=http://localhost:8000
VITE_WS_BASE_URL=ws://localhost:8000
```

---

## 2. CORS Configuration

```python
# api.py:674-684
_origins = get_allowed_origins()
# Default: ["http://localhost:5173", "http://localhost:5174", "http://localhost:3000"]
# Extension origins: ALLOWED_EXTENSION_ORIGINS env var
app.add_middleware(CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```

**Status:** ✅ CORS configured. No violations for local dev.  
**Production Action Required:** Set `ALLOWED_ORIGINS` to actual production domain(s).

---

## 3. JWT Propagation Audit

### Current State
`api.js` does **not** inject `Authorization: Bearer <token>` headers.  
Routes requiring auth rely on the client passing tokens explicitly.

### Recommendation
Update `api.js` to auto-attach the Supabase session token:

```js
// Add to api.js — resolveHeaders()
import { supabase } from './supabaseClient';

async function resolveHeaders(extra = {}) {
  const { data: { session } } = await supabase.auth.getSession();
  const auth = session?.access_token
    ? { Authorization: `Bearer ${session.access_token}` }
    : {};
  return { 'Content-Type': 'application/json', ...auth, ...extra };
}
```

---

## 4. Middleware Stack Execution Order

```
[OUTERMOST] CORSMiddleware         — handles OPTIONS preflight
            GZipMiddleware         — compresses responses
            TraceContextMiddleware — seeds trace_id
            InputGuardrailMiddleware — scans POST bodies
            TenantMiddleware       — extracts tenant (EXCLUDED_PATHS applied)
            BulkheadMiddleware     — concurrency lane separation
            BudgetMiddleware       — enforces wallet budget (EXEMPT_PATHS applied)
            IdempotencyMiddleware  — deduplicates mutations
            TracingMiddleware      — records spans
            @middleware billing_kill_switch — blocks disabled entities (PUBLIC_BILLING_PATHS exempt)
            @middleware admission_middleware — token bucket gate
            @middleware request_context_middleware — metrics + trace propagation
[INNERMOST] Route handlers
```

### Patched Public Exemptions
| Path | TenantMW | BudgetMW | KillSwitchMW |
|------|----------|----------|--------------|
| `/api/billing/plans` | ✅ | ✅ | ✅ |
| `/billing/plans` | ✅ | ✅ | ✅ |
| `/health`, `/metrics` | ✅ | ✅ | n/a |
| `/v2/jobs/analyze` | ✅ | ✅ | n/a |

---

## 5. Identified Frontend Runtime Errors

| Error | Root Cause | Status |
|-------|-----------|--------|
| `401 Unauthorized` on `/api/billing/plans` | `billing_kill_switch_middleware` blocked all `/api/billing/*` | ✅ FIXED |
| `402 Payment Required` on `/v2/jobs/analyze` | No funded wallet / active subscription for guest user | ⚠️ EXPECTED |
| Vite proxy stripping `/api` prefix | `rewrite` in `vite.config.js` | ✅ FIXED |
| `active=1` SQL error in billing checker | PostgreSQL boolean vs integer | ✅ FIXED |
| Sentry offline | No `SENTRY_DSN` | INFO only |

---

## 6. WebSocket Connectivity

| Endpoint | File | Status |
|----------|------|--------|
| `ws://localhost:8000/ws/events` | `routers/events_gateway.py` | ✅ Registered |
| WebSocket auth | JWT required via query param or header | Verify client sends token |

---

## 7. Retry Logic

- Frontend `api.js`: **No retry logic** — single-shot fetch  
- **Recommendation:** Add exponential backoff for 5xx errors:

```js
async function fetchWithRetry(url, options, retries = 3) {
  for (let i = 0; i < retries; i++) {
    const resp = await fetch(url, options);
    if (resp.status < 500) return resp;
    await new Promise(r => setTimeout(r, 300 * Math.pow(2, i)));
  }
  throw new Error('Max retries exceeded');
}
```

---

## 8. Production Readiness Checklist

- [ ] Set `VITE_API_BASE_URL` in production `.env`
- [ ] Set `ALLOWED_ORIGINS` to production domain
- [ ] Enable `SENTRY_DSN` for frontend error tracking
- [ ] Add auto-JWT injection to `api.js`
- [ ] Add retry logic for network failures
- [ ] Set React Router v7 future flags
- [x] Fix Vite proxy configuration
- [x] Fix middleware whitelist for public endpoints
- [x] Fix `billing_kill_switch_middleware` path exemption
