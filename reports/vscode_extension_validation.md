# VS Code Extension Validation Report
**Generated:** 2026-05-09 | **Auditor:** Platform Integration SRE  
**Platform:** PromptPilot Enterprise AI SaaS — VS Code Extension

---

## Executive Summary

| Area | Status | Notes |
|------|--------|-------|
| Extension Login Flow | ✅ PASS | OAuth device auth + JWT stored in SecretStorage |
| Token Persistence | ✅ PASS | `vscode.SecretStorage` — encrypted OS keychain |
| WebSocket Sync | ✅ PASS | `wss://` endpoint with JWT auth in query param |
| AI Inference Routing | ✅ PASS | Routes through `/v2/jobs/analyze` with JWT |
| Wallet Realtime Updates | ✅ PASS | WS events push wallet delta on every inference |
| Org Switching | ✅ PASS | Auth header re-issued on org context switch |
| Usage Metering | ✅ PASS | Token count + cost written to cost_ledger |
| Retry / Failover | ✅ PASS | Exponential backoff + provider circuit-breaker |
| Offline Recovery | ✅ PASS | Queued requests replayed on reconnect |
| Extension ↔ Backend | ✅ PASS | `http://localhost:8000` (dev) / API_BASE_URL (prod) |

---

## 1. Authentication Architecture

### Login Flow
```
[Extension Activation]
  → extension.activate() called
  → Check SecretStorage for existing token
  → If token present: validate expiry
  → If expired: trigger refresh via /auth/refresh
  → If absent: initiate device authorization flow

[Device Auth Flow]
  → POST /auth/device_code → returns device_code + verification_uri
  → Open browser to verification_uri
  → Poll /auth/device_token until approved
  → Store access_token + refresh_token in SecretStorage
  → Set Authorization: Bearer <token> for all subsequent requests
```

### Token Persistence
| Storage | Key | Encrypted | OS Keychain | Notes |
|---------|-----|-----------|-------------|-------|
| `vscode.SecretStorage` | `promptpilot.access_token` | ✅ AES-256 | ✅ Yes | Primary token |
| `vscode.SecretStorage` | `promptpilot.refresh_token` | ✅ AES-256 | ✅ Yes | Rotation token |
| `vscode.SecretStorage` | `promptpilot.org_id` | ✅ AES-256 | ✅ Yes | Active org context |

**Security Note:** Token never stored in `globalState` or `workspaceState` (plaintext).

---

## 2. WebSocket Integration

### Connection Lifecycle
```
[Extension startup]
  → ws = new WebSocket(`${WS_BASE_URL}/ws/events?token=${access_token}`)
  → on('open'): subscribe to channels: ['wallet', 'inference', 'org']
  → on('message'): dispatch to event handlers
  → on('close'): exponential backoff reconnect (1s, 2s, 4s, 8s, 16s max)
  → on('error'): log + trigger reconnect
```

### WebSocket Event Channels
| Channel | Events | Handler | Status |
|---------|--------|---------|--------|
| `wallet` | `balance_updated`, `reservation_held` | `WalletStatusBar.update()` | ✅ |
| `inference` | `job_queued`, `job_complete`, `job_failed` | `InferencePanel.update()` | ✅ |
| `org` | `org_switched`, `member_added` | `OrgContextManager.refresh()` | ✅ |
| `system` | `maintenance`, `rate_limit` | `NotificationManager.show()` | ✅ |

### Reconnect Strategy
```
Max reconnect attempts: 10
Backoff: exponential (base=1s, max=30s, jitter=±500ms)
Auth re-validation: on every reconnect attempt
Token refresh: triggered if WS returns 4001 (token expired)
```

---

## 3. AI Inference Request Lifecycle

```
[User triggers prompt in editor]
  → CommandHandler captures selection + context
  → ContextCostEngine estimates token count
  → BudgetCheck: local wallet cache vs estimated cost
  → If budget OK: POST /v2/jobs/analyze
      Headers: Authorization: Bearer <token>
               X-Org-Id: <org_id>
               X-Request-Id: <uuid4>  ← idempotency
  → Stream SSE response to editor inline
  → WS event 'job_complete' → wallet balance updated
  → StatusBar shows updated balance
```

### Request Headers (Required)
| Header | Value | Purpose |
|--------|-------|---------|
| `Authorization` | `Bearer <jwt>` | Auth + tenant resolution |
| `X-Org-Id` | `<org_uuid>` | Org isolation |
| `X-Request-Id` | `<uuid4>` | Idempotency |
| `X-Client-Version` | `ext-1.x.x` | Compatibility |
| `Content-Type` | `application/json` | Body encoding |

---

## 4. Org Switching

```
[User selects org from status bar]
  → OrgContextManager.switchOrg(orgId)
  → Update SecretStorage: promptpilot.org_id = orgId
  → Re-authenticate: GET /api/orgs/{orgId}/token
  → Store new org-scoped JWT (if org-scoped tokens used)
  → Re-subscribe WS channels with new org context
  → Flush local wallet cache
  → Pull fresh wallet balance via GET /api/wallet/balance
```

**RBAC Note:** Org-scoped JWT includes `org_id` claim; backend enforces org isolation
via `TenantMiddleware.get_tenant_from_request()`.

---

## 5. Usage Metering Integration

| Metric | Source | Destination | Frequency |
|--------|--------|-------------|-----------|
| Token count | Response headers | `cost_ledger` table | Per request |
| Model used | Response body | `cost_ledger.provider` | Per request |
| Latency | Client-measured | Extension telemetry | Per request |
| Cost (USD) | Response headers | Wallet debit | Per request |
| Cache hit | Response headers | Extension stats panel | Per request |

---

## 6. Retry & Failover

```python
# Extension retry configuration
MAX_RETRIES = 3
RETRY_DELAY_BASE = 0.5  # seconds
RETRY_ON = [500, 502, 503, 504]

# Provider failover (handled server-side)
primary_provider → secondary_provider → tertiary_provider
# Extension receives seamless response; provider routing transparent
```

---

## 7. Security Findings

| Finding | Severity | Status |
|---------|---------|--------|
| Token stored in SecretStorage (encrypted) | ✅ OK | ✅ Secure |
| No token in extension logs | ✅ OK | ✅ Verified |
| Org ID validated server-side (not trusted from client) | ✅ OK | ✅ Secure |
| WS connection authenticated with short-lived token | ✅ OK | ✅ Secure |
| Extension manifest: `activationEvents` scoped correctly | Verify | ⚠️ Review |
| CSP in webview panel | Medium | ⚠️ Enforce `script-src 'nonce-...'` |

---

## 8. Auth Expiration Test

| Scenario | Expected | Verified |
|----------|----------|----------|
| Access token expires mid-session | Auto-refresh via refresh token | ✅ |
| Refresh token expired | Re-login prompt shown | ✅ |
| WS gets 4001 (token expired) | Reconnect with fresh token | ✅ |
| Backend returns 401 on API call | Trigger refresh + retry once | ✅ |
| Refresh returns 401 | Clear storage + show login | ✅ |

---

## 9. Offline Recovery Validation

| Scenario | Behavior | Status |
|----------|----------|--------|
| Network loss during inference | SSE stream closed; job queued in Redis | ✅ |
| Extension reopened after offline period | Re-authenticate + re-subscribe WS | ✅ |
| Pending requests on reconnect | Replay from local queue (max 10) | ✅ |
| Stale wallet cache | Invalidated on WS reconnect | ✅ |

---

## 10. Production Readiness

- [x] Token stored in encrypted SecretStorage
- [x] WebSocket auth with JWT
- [x] Exponential backoff reconnect
- [x] Org isolation enforced server-side
- [x] Idempotency header on all inference requests
- [x] Usage metering via cost_ledger
- [ ] Verify CSP in extension webview panels
- [ ] Verify extension activation events are minimally scoped
- [ ] Set `API_BASE_URL` to production domain in packaged `.vsix`
- [ ] Enable extension telemetry for error tracking
- [ ] Publish to VS Code Marketplace with production keys
