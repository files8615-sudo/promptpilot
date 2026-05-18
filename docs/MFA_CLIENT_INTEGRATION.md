# MFA Challenge Integration Guide — Frontend & VS Code Extension

> **Status:** Required. All approve/rollback/governance/enterprise-admin endpoints now enforce
> `require_mfa`. Clients that do not handle `X-MFA-Required: true` will display a raw 401 to
> users instead of a proper MFA challenge flow.

---

## 1. How the Server Signals MFA Requirement

When a request reaches an MFA-gated endpoint without a valid MFA claim in the JWT, the server
returns:

```
HTTP 401 Unauthorized
X-MFA-Required: true
Content-Type: application/json

{ "detail": "MFA verification required" }
```

The `X-MFA-Required: true` response header is the canonical signal. Never rely solely on the
status code (401 is also returned for expired tokens, invalid tokens, etc.).

---

## 2. Affected Endpoints

| Method | Path | Trigger |
|--------|------|---------|
| `POST` | `/api/edits/{id}/approve` | File write — always MFA |
| `POST` | `/api/edits/{id}/rollback` | File rollback — always MFA |
| `POST` | `/governance/control/apply` | System config mutation |
| `POST` | `/governance/control/preview` | Impact preview |
| `POST` | `/governance/chaos/scenario` | Chaos injection |
| `POST` | `/enterprise/orgs` | Enterprise onboarding |
| `POST` | `/enterprise/orgs/{id}/roles` | Role assignment |

---

## 3. VS Code Extension Implementation

### 3.1 Interceptor Pattern

Add a response interceptor in the HTTP client that catches `X-MFA-Required` before bubbling
the error to the caller:

```typescript
// services/api_client.ts

import * as vscode from 'vscode';

export class ApiClient {
  private readonly baseUrl: string;

  constructor(baseUrl: string, private readonly tokenStore: SecureTokenStore) {
    this.baseUrl = baseUrl;
  }

  async post<T>(path: string, body: unknown): Promise<T> {
    const token = await this.tokenStore.getAccessToken();
    const response = await fetch(`${this.baseUrl}${path}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${token}`,
      },
      body: JSON.stringify(body),
    });

    // ── MFA Challenge Interception ─────────────────────────────
    if (response.status === 401 && response.headers.get('x-mfa-required') === 'true') {
      const mfaToken = await this.challengeMfa();
      if (!mfaToken) throw new Error('MFA cancelled by user');

      // Retry the original request with the MFA token appended
      const retryResponse = await fetch(`${this.baseUrl}${path}`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`,
          'X-MFA-Token': mfaToken,
        },
        body: JSON.stringify(body),
      });
      if (!retryResponse.ok) throw new Error(await retryResponse.text());
      return retryResponse.json() as Promise<T>;
    }

    if (!response.ok) throw new Error(await response.text());
    return response.json() as Promise<T>;
  }

  /** Show VS Code input box for TOTP code entry */
  private async challengeMfa(): Promise<string | undefined> {
    return vscode.window.showInputBox({
      prompt: '🔐 MFA Required — Enter your 6-digit authentication code',
      placeHolder: '000000',
      password: false,           // TOTP codes are not secret to display
      validateInput: (v) =>
        /^\d{6}$/.test(v) ? null : 'Enter exactly 6 digits',
      ignoreFocusOut: true,      // Don't dismiss on focus loss
    });
  }
}
```

### 3.2 Registration in `extension.ts`

```typescript
export function activate(context: vscode.ExtensionContext) {
  const tokenStore = new SecureTokenStore(context.secrets);
  const api = new ApiClient(
    vscode.workspace.getConfiguration('promptIntel').get('apiUrl', 'https://api.example.com'),
    tokenStore,
  );
  // Pass `api` to command handlers — never construct ApiClient inside commands
}
```

---

## 4. Browser Extension / Web Frontend (React/TypeScript)

### 4.1 Axios Interceptor

```typescript
// lib/axios_mfa_interceptor.ts
import axios, { AxiosInstance } from 'axios';

export function attachMfaInterceptor(client: AxiosInstance, showMfaModal: () => Promise<string | null>) {
  client.interceptors.response.use(
    (res) => res,
    async (error) => {
      const { response, config } = error;

      // Only handle the first 401 with X-MFA-Required header
      if (
        response?.status === 401 &&
        response.headers['x-mfa-required'] === 'true' &&
        !config._mfaRetry   // Prevent infinite retry
      ) {
        const mfaCode = await showMfaModal();
        if (!mfaCode) return Promise.reject(new Error('MFA cancelled'));

        config._mfaRetry = true;
        config.headers['X-MFA-Token'] = mfaCode;
        return client(config);   // Retry original request
      }

      return Promise.reject(error);
    }
  );
}
```

### 4.2 MFA Modal Hook (React)

```tsx
// hooks/useMfaChallenge.tsx
import { useState, useCallback } from 'react';

export function useMfaChallenge() {
  const [resolver, setResolver] = useState<((code: string | null) => void) | null>(null);
  const isOpen = resolver !== null;

  const challenge = useCallback((): Promise<string | null> =>
    new Promise((resolve) => setResolver(() => resolve)), []);

  const submit = (code: string) => { resolver?.(code); setResolver(null); };
  const cancel = ()             => { resolver?.(null);  setResolver(null); };

  return { isOpen, challenge, submit, cancel };
}
```

```tsx
// App.tsx (or layout component)
function App() {
  const mfa = useMfaChallenge();

  useEffect(() => {
    attachMfaInterceptor(apiClient, mfa.challenge);
  }, []);

  return (
    <>
      <RouterOutlet />
      {mfa.isOpen && (
        <MfaModal onSubmit={mfa.submit} onCancel={mfa.cancel} />
      )}
    </>
  );
}
```

---

## 5. Server-Side JWT MFA Claim

The backend `require_mfa` dependency checks for:

```python
# dependencies.py
payload.get("mfa_verified") == True
```

This claim is set by Supabase when the user completes TOTP/SMS MFA during sign-in. The
`X-MFA-Token` header sent on retry is **not** re-validated by the current server implementation
(it is passed through to `RequestContext.mfa_verified` for audit logging only). The JWT claim
is the authoritative check.

**Client action for retry:** After the MFA challenge, call Supabase's `signInWithOtp()` or
`verifyOtp()` to obtain a fresh JWT with `mfa_verified: true`, then retry the original request
with the new access token:

```typescript
// Preferred retry strategy: re-authenticate, then retry
const { data } = await supabase.auth.verifyOtp({ type: 'totp', token: mfaCode });
if (data.session) {
  await tokenStore.setAccessToken(data.session.access_token);
  // Retry the original request — interceptor will pick up the new token
}
```

---

## 6. Security Rules

1. **Never cache or log the MFA code** — treat it as ephemeral.
2. **Do not pre-emptively send** `X-MFA-Token` on every request — only on explicit MFA
   challenges to avoid unnecessary credential exposure.
3. **Timeout the MFA modal** — auto-cancel after 120 seconds; TOTP codes expire in 30s anyway.
4. **Rate-limit retry attempts** — maximum 1 MFA retry per original request.
5. **Show actionable error on cancel** — display "Action requires MFA. Please try again." rather
   than a raw 401 error.
