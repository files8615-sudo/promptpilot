# VS Code Extension — Secure Token Storage Guide

> **Status:** Reference document. No VS Code extension directory exists yet.
> Implement this pattern when building the VS Code extension.

## Problem

JWTs stored in VS Code's global state (`context.globalState`) are visible via the VS Code DevTools memory inspector. An attacker with local machine access can extract the token.

## Solution: `vscode.SecretStorage`

VS Code 1.53+ provides `SecretStorage`, which uses the OS credential manager (Keychain on macOS, Credential Manager on Windows, libsecret on Linux). It is the **only** approved storage mechanism for credentials in VS Code extensions.

## Implementation Pattern

```typescript
// services/secure_token_store.ts

import * as vscode from 'vscode';

const TOKEN_KEY = 'pi.auth.accessToken';
const REFRESH_KEY = 'pi.auth.refreshToken';

export class SecureTokenStore {
  constructor(private readonly secrets: vscode.SecretStorage) {}

  async setAccessToken(token: string): Promise<void> {
    await this.secrets.store(TOKEN_KEY, token);
  }

  async getAccessToken(): Promise<string | undefined> {
    return this.secrets.get(TOKEN_KEY);
  }

  async setRefreshToken(token: string): Promise<void> {
    await this.secrets.store(REFRESH_KEY, token);
  }

  async getRefreshToken(): Promise<string | undefined> {
    return this.secrets.get(REFRESH_KEY);
  }

  async clearAll(): Promise<void> {
    await this.secrets.delete(TOKEN_KEY);
    await this.secrets.delete(REFRESH_KEY);
  }
}
```

## Registration in `extension.ts`

```typescript
export function activate(context: vscode.ExtensionContext) {
  const tokenStore = new SecureTokenStore(context.secrets);
  // Pass tokenStore to auth service — never use globalState for tokens.
}
```

## LRU Cache Pattern (Task V-03)

For caching recent prompt results in the extension without risk of memory bloat:

```typescript
class LRUCache<K, V> {
  private map = new Map<K, V>();
  constructor(private maxSize: number) {}

  get(key: K): V | undefined {
    const val = this.map.get(key);
    if (val !== undefined) {
      // Re-insert to mark as recently used
      this.map.delete(key);
      this.map.set(key, val);
    }
    return val;
  }

  set(key: K, value: V): void {
    if (this.map.has(key)) this.map.delete(key);
    else if (this.map.size >= this.maxSize) {
      // Evict the oldest entry (first in iteration order)
      this.map.delete(this.map.keys().next().value);
    }
    this.map.set(key, value);
  }
}

// Usage: cache last 50 prompt results in memory only (never on disk)
const promptCache = new LRUCache<string, object>(50);
```

## Security Rules

1. **Never** store tokens in `globalState`, `workspaceState`, or `localStorage`.
2. **Always** clear `SecretStorage` on sign-out.
3. **Never** log token values — log only token presence (`!!token`).
4. Token validation (expiry check) must happen **before** each API call.
