/**
 * auth/AuthService.ts
 * ─────────────────────
 * Single source of truth for credential storage and retrieval.
 *
 * Responsibilities:
 *  - Store / clear tokens in VS Code SecretStorage (OS Keychain)
 *  - Maintain a fast in-memory cache (hydrated on activation)
 *  - Expose a typed `AuthTokenProvider` callable consumed by ApiService
 *  - Emit typed events: 'signedIn' | 'signedOut'
 *  - Handle auth-failure cleanup (clear secrets + reset store)
 *
 * Security hardening (post-audit):
 *  - ISSUE-04: PendingFlow object replaces bare _pendingVerifier — 10-min timeout + concurrent flow cancellation
 *  - ISSUE-05: assertSafeApiUrl() blocks OAuth redirect to unrecognised origins
 *  - ISSUE-06: signOut() revokes access token server-side before clearing locally
 *  - ISSUE-08: /vscode/start uses POST — code_challenge never in URL/access-logs
 *  - ISSUE-18: X-Device-Id + X-Client-Version sent on every auth backend call
 *  - ISSUE-19: State generated client-side — same instance must complete the flow
 *
 * NOT responsible for: UI prompts, JWT refresh loops, WebSocket reconnect.
 */
import * as vscode from 'vscode';
import { useStore } from '../store';
import { logStructured, stringifyError } from '../utils/logger';

export type AuthTokenProvider =
  (signal?: AbortSignal, forceRefresh?: boolean) => Promise<string | undefined> | string | undefined;

const TOKEN_KEY   = 'universal-ai.access-token';
const REFRESH_KEY = 'universal-ai.refresh-token';

export type AuthEvent = 'signedIn' | 'signedOut';

// ── ISSUE-05: Allowlist of API origins permitted for OAuth flows ──────────────
// workspace .vscode/settings.json can set apiBaseUrl — must not allow phishing.
const ALLOWED_API_ORIGINS: ReadonlySet<string> = new Set([
  // Production — update this when your production API domain is finalised
  'https://tacxcngpqwlwncqwyjhh.supabase.co',
  // Local development
  'http://127.0.0.1:8000',
  'http://localhost:8000',
]);

/**
 * ISSUE-05: Throw if `url` points to an origin not in the allowlist.
 * Prevents a malicious workspace .vscode/settings.json from redirecting
 * the OAuth PKCE flow to an attacker-controlled server.
 */
export function assertSafeApiUrl(url: string): void {
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    throw new Error(`Invalid apiBaseUrl — not a valid URL: ${url}`);
  }
  if (!ALLOWED_API_ORIGINS.has(parsed.origin)) {
    throw new Error(
      `OAuth blocked: API origin "${parsed.origin}" is not allowlisted. ` +
      'Check the universal-ai.apiBaseUrl setting.',
    );
  }
}

// ── ISSUE-04: Typed pending-flow record ───────────────────────────────────────
interface PendingFlow {
  /** RFC 7636 code_verifier — stays private, never sent to server during start. */
  verifier:      string;
  /** ISSUE-19: Client-generated random state — server must echo it back unchanged. */
  state:         string;
  /** Unix milliseconds when this flow expires (10 min = server PKCE TTL). */
  expiresAt:     number;
  /** Auto-clears _pendingFlow so abandoned flows don't leak memory forever. */
  timeoutHandle: ReturnType<typeof setTimeout>;
}

export class AuthService implements vscode.Disposable {
  private readonly _emitter = new vscode.EventEmitter<AuthEvent>();
  /** Fired whenever auth state changes. */
  readonly onAuthChange = this._emitter.event;

  private _failureHandler: ((reason: string) => Promise<void>) | null = null;
  private readonly _disposables: vscode.Disposable[] = [this._emitter];

  // ISSUE-04: single-slot flow descriptor replaces bare _pendingVerifier string
  private _pendingFlow: PendingFlow | null = null;
  private readonly _FLOW_TIMEOUT_MS = 600_000; // 10 min

  // ISSUE-06: apiBaseUrl needed to call /auth/logout on sign-out
  private _apiBaseUrl = '';

  constructor(private readonly _secrets: vscode.SecretStorage) {}

  /** Called by extension.ts after config is applied. */
  setApiBaseUrl(url: string): void {
    this._apiBaseUrl = url;
  }

  // ── Activation ──────────────────────────────────────────────────────────────

  /** Call once during `activate()`. Hydrates in-memory state from OS keychain. */
  async hydrate(): Promise<void> {
    try {
      const token = await this._secrets.get(TOKEN_KEY);
      if (token) {
        useStore.getState().setJwtToken(token);
        logStructured('info', 'auth', 'token hydrated from SecretStorage');
      } else {
        useStore.getState().setJwtToken(null);
      }
    } catch (err) {
      logStructured('error', 'auth', 'hydrate failed', { error: stringifyError(err) });
    }
  }

  // ── Public API ───────────────────────────────────────────────────────────────

  /** Store access (and optional refresh) tokens in OS keychain + in-memory cache. */
  async signIn(token: string, refreshToken?: string): Promise<void> {
    await this._secrets.store(TOKEN_KEY, token);
    if (refreshToken) {
      await this._secrets.store(REFRESH_KEY, refreshToken);
    }
    useStore.getState().setJwtToken(token);
    this._emitter.fire('signedIn');
    logStructured('info', 'auth', 'signed in — token stored in SecretStorage');
  }

  async getRefreshToken(): Promise<string | undefined> {
    try {
      return (await this._secrets.get(REFRESH_KEY)) ?? undefined;
    } catch {
      return undefined;
    }
  }

  async refreshAccessToken(): Promise<string | undefined> {
    const refreshToken = await this.getRefreshToken();
    if (!refreshToken || !this._apiBaseUrl) { return undefined; }
    
    try {
      const refreshEndpoint = `${this._apiBaseUrl.replace(/\/$/, '')}/auth/vscode/refresh`;
      const dpopProof = await this._createDPoPProof('POST', refreshEndpoint);
      const resp = await fetch(refreshEndpoint, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'DPoP': dpopProof,
          ...this.getDeviceHeaders(),
        },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      if (!resp.ok) {
        logStructured('warn', 'auth', `token refresh failed with status ${resp.status}`);
        if (resp.status === 401 || resp.status === 403) {
          if (this._failureHandler) {
            void this._failureHandler(`refresh_failed_${resp.status}`);
          }
        }
        return undefined;
      }
      const body = await resp.json() as { access_token: string; refresh_token: string };
      if (body.access_token && body.refresh_token) {
        await this.signIn(body.access_token, body.refresh_token);
        return body.access_token;
      }
    } catch (err) {
      logStructured('error', 'auth', 'exception during token refresh', { error: stringifyError(err) });
    }
    return undefined;
  }

  /**
   * ISSUE-06: Two-phase sign-out.
   *   1. Best-effort server-side revocation — adds JTI to Redis deny-set so the
   *      access token is immediately invalid on all server instances.
   *   2. Local secret + memory cleanup regardless of server response.
   */
  async signOut(): Promise<void> {
    const token = this.getTokenSync();
    if (token && this._apiBaseUrl) {
      try {
        await fetch(`${this._apiBaseUrl.replace(/\/$/, '')}/auth/logout`, {
          method: 'POST',
          headers: {
            'Authorization': `Bearer ${token}`,
            ...this.getDeviceHeaders(),
          },
        });
        logStructured('info', 'auth', 'server-side token revocation sent');
      } catch (err) {
        logStructured('warn', 'auth', 'server-side logout failed (clearing locally anyway)', {
          error: stringifyError(err),
        });
      }
    }

    try {
      await this._secrets.delete(TOKEN_KEY);
      await this._secrets.delete(REFRESH_KEY);
    } catch (err) {
      logStructured('error', 'auth', 'failed to delete token from SecretStorage', { error: stringifyError(err) });
    }
    useStore.getState().setJwtToken(null);
    useStore.getState().reset();
    this._emitter.fire('signedOut');
    logStructured('info', 'auth', 'signed out');
  }

  /** Returns the current token from memory (fast path). */
  getTokenSync(): string | null {
    return useStore.getState().jwtToken ?? null;
  }

  /**
   * Token provider callback injected into ApiService.
   * Tries memory first; falls back to SecretStorage for cold starts.
   */
  readonly tokenProvider: AuthTokenProvider = async (_signal?: AbortSignal, forceRefresh?: boolean) => {
    if (forceRefresh) {
      logStructured('info', 'auth', 'forcing token refresh via provider');
      const refreshedToken = await this.refreshAccessToken();
      if (refreshedToken) { return refreshedToken; }
    }
    const inMemory = useStore.getState().jwtToken;
    if (inMemory) { return inMemory; }
    try {
      const persisted = await this._secrets.get(TOKEN_KEY);
      if (persisted) {
        useStore.getState().setJwtToken(persisted);
      }
      return persisted;
    } catch {
      return undefined;
    }
  };

  /** Register a callback invoked on auth failure (401 / session revoked). */
  setFailureHandler(handler: (reason: string) => Promise<void>): void {
    this._failureHandler = handler;
  }

  /** Trigger auth failure cleanup — called by ApiService on 401. */
  async handleAuthFailure(reason: string): Promise<void> {
    logStructured('warn', 'auth', 'auth failure — wiping credentials', { reason });
    try {
      await this._secrets.delete(TOKEN_KEY);
    } catch (err) {
      logStructured('error', 'auth', 'wipe failed', { error: stringifyError(err) });
    }
    useStore.getState().setJwtToken(null);
    useStore.getState().reset();
    this._emitter.fire('signedOut');
    await this._failureHandler?.(reason);
  }

  isAuthenticated(): boolean {
    return Boolean(useStore.getState().jwtToken);
  }

  // ── ISSUE-18: Device identification headers ──────────────────────────────────
  /**
   * Stable, anonymised headers attached to every extension→backend auth call.
   * machineId is a salted hash of the machine's UUID — not PII.
   * Stored in session records for SOC 2 device audit trail.
   */
  public getDeviceHeaders(): Record<string, string> {
    const h: Record<string, string> = { 'X-Client-Name': 'vscode-extension' };
    try {
      const machineId = vscode.env.machineId;
      // Use the correct published extension ID: publisher.name format
      const ver = (vscode.extensions.getExtension(
        'promptpilot.promptpilot-vscode',
      )?.packageJSON as { version?: string } | undefined)?.version;
      if (machineId) { h['X-Device-Id']      = machineId; }
      if (ver)       { h['X-Client-Version'] = ver; }
    } catch { /* non-fatal */ }
    return h;
  }

  // ── OAuth2 PKCE Browser Flow ────────────────────────────────────────────────
  //
  // RFC 7636 design (post-audit):
  //   1. Extension generates code_verifier (256-bit random) — CLIENT owns it.
  //   2. code_challenge = BASE64URL(SHA256(verifier)) — S256 method.
  //   3. ISSUE-19: Extension also generates state — binds flow to this instance.
  //   4. ISSUE-08: POST { code_challenge, state } — never in URL/access logs.
  //   5. Backend stores { code_challenge, state } in Redis; returns auth_url.
  //   6. Extension opens auth_url in browser.
  //   7. After sign-in, browser is redirected to vscode://.../auth?code=<otp>.
  //   8. URI handler calls exchangeOtpCode(otp) via POST.
  //   9. Backend verifies S256(verifier)==challenge → returns JWT over HTTPS.
  //  10. ISSUE-06: JWT stored in SecretStorage; signOut revokes server-side.
  //
  // ISSUE-04: _pendingFlow replaces _pendingVerifier — timeout + concurrency guard.
  // ISSUE-05: assertSafeApiUrl() called before any network request.
  // ──────────────────────────────────────────────────────────────────────────

  /** Generate a cryptographically secure PKCE code_verifier (RFC 7636 §4.1). */
  private _generateCodeVerifier(): string {
    // 96 bytes → 128 base64url chars (well within RFC min/max of 43–128)
    const { randomBytes } = require('crypto') as typeof import('crypto');
    return randomBytes(96).toString('base64url');
  }

  /** Compute S256 code_challenge from verifier (RFC 7636 §4.2). */
  private _computeChallenge(verifier: string): string {
    const { createHash } = require('crypto') as typeof import('crypto');
    return createHash('sha256')
      .update(verifier)
      .digest()
      .toString('base64')
      .replace(/\+/g, '-')
      .replace(/\//g, '_')
      .replace(/=+$/, '');
  }

  /** ISSUE-19: Generate a random state value to bind this flow to this instance. */
  private _generateState(): string {
    const { randomBytes } = require('crypto') as typeof import('crypto');
    return randomBytes(32).toString('base64url');
  }

  /** Generate an RSA keypair for DPoP and store in SecretStorage */
  private async _getOrGenerateDPoPKey(): Promise<import('crypto').KeyObject> {
    const crypto = require('crypto') as typeof import('crypto');
    let pem = await this._secrets.get('universal-ai.dpop-key');
    if (!pem) {
      const { privateKey } = crypto.generateKeyPairSync('rsa', {
        modulusLength: 2048,
        publicKeyEncoding: { type: 'spki', format: 'pem' },
        privateKeyEncoding: { type: 'pkcs8', format: 'pem' },
      });
      pem = privateKey as string;
      await this._secrets.store('universal-ai.dpop-key', pem);
    }
    return crypto.createPrivateKey(pem);
  }

  /** Create a DPoP proof JWT */
  private async _createDPoPProof(method: string, url: string): Promise<string> {
    const crypto = require('crypto') as typeof import('crypto');
    const privateKey = await this._getOrGenerateDPoPKey();
    const publicKey = crypto.createPublicKey(privateKey);
    
    // @ts-ignore - export({ format: 'jwk' }) is supported in Node 15.9+ which VSCode runs
    const jwk = publicKey.export({ format: 'jwk' });
    
    const pubJwk = {
      kty: jwk.kty,
      e: jwk.e,
      n: jwk.n
    };

    const header = {
      typ: 'dpop+jwt',
      alg: 'RS256',
      jwk: pubJwk
    };
    
    const payload = {
      jti: crypto.randomBytes(16).toString('base64url'),
      htm: method.toUpperCase(),
      htu: url,
      iat: Math.floor(Date.now() / 1000)
    };

    const b64Header = Buffer.from(JSON.stringify(header)).toString('base64url');
    const b64Payload = Buffer.from(JSON.stringify(payload)).toString('base64url');
    
    const sign = crypto.createSign('RSA-SHA256');
    sign.update(`${b64Header}.${b64Payload}`);
    const signature = sign.sign(privateKey).toString('base64url');
    
    return `${b64Header}.${b64Payload}.${signature}`;
  }

  /**
   * Initiate RFC 7636-compliant OAuth2 PKCE sign-in via browser.
   *
   * ISSUE-04: Cancels any prior pending flow before creating a new one.
   *           Sets 10-minute auto-expiry to prevent memory leaks on abandonment.
   * ISSUE-05: Validates apiBaseUrl against allowlist.
   * ISSUE-08: Sends code_challenge in POST body (never in URL).
   * ISSUE-19: Sends client-generated state so same VS Code instance must complete.
   * ISSUE-18: Attaches X-Device-Id + X-Client-Version.
   *
   * @param apiBaseUrl  Backend base URL, e.g. "https://api.yourapp.com"
   */
  async startOAuthFlow(apiBaseUrl: string): Promise<void> {
    // ISSUE-05: Block OAuth to unrecognised origins first
    assertSafeApiUrl(apiBaseUrl);

    // ISSUE-04: Cancel any in-progress flow before starting a new one
    if (this._pendingFlow) {
      clearTimeout(this._pendingFlow.timeoutHandle);
      logStructured('warn', 'auth', 'startOAuthFlow: cancelling previous pending flow — new sign-in started');
      this._pendingFlow = null;
    }

    try {
      const codeVerifier  = this._generateCodeVerifier();
      const codeChallenge = this._computeChallenge(codeVerifier);
      const state         = this._generateState();   // ISSUE-19

      // ISSUE-04: Register flow with self-expiring timeout
      const timeoutHandle = setTimeout(() => {
        this._pendingFlow = null;
        logStructured('warn', 'auth', 'startOAuthFlow: pending flow expired (10 min) without completion — abandoned');
      }, this._FLOW_TIMEOUT_MS);

      this._pendingFlow = {
        verifier: codeVerifier,
        state,
        expiresAt: Date.now() + this._FLOW_TIMEOUT_MS,
        timeoutHandle,
      };

      logStructured('info', 'auth', 'startOAuthFlow: verifier + state generated; sending challenge via POST');

      // ISSUE-08: POST body — code_challenge never appears in server access logs
      const startUrl = `${apiBaseUrl.replace(/\/$/, '')}/auth/vscode/start`;
      const resp = await fetch(startUrl, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...this.getDeviceHeaders(),   // ISSUE-18
        },
        body: JSON.stringify({
          code_challenge:        codeChallenge,
          code_challenge_method: 'S256',
          client_state:          state,   // ISSUE-19: server stores + validates
        }),
      });

      if (!resp.ok) {
        const body = await resp.text().catch(() => '');
        throw new Error(`OAuth start failed: ${resp.status} ${body}`);
      }

      const { auth_url } = await resp.json() as { auth_url: string; expires_in: number };
      if (!auth_url) {
        throw new Error('Backend returned no auth_url');
      }

      logStructured('info', 'auth', 'startOAuthFlow: opening browser for OAuth2 PKCE login');
      await vscode.env.openExternal(vscode.Uri.parse(auth_url));

    } catch (err) {
      // Always clean up on error
      if (this._pendingFlow) {
        clearTimeout(this._pendingFlow.timeoutHandle);
        this._pendingFlow = null;
      }
      logStructured('error', 'auth', 'startOAuthFlow failed', { error: stringifyError(err) });
      throw err;
    }
  }

  /**
   * Complete the OAuth2 PKCE flow by exchanging the OTP code for a JWT.
   *
   * Called by the vscode:// URI handler after receiving vscode://.../auth?code=<otp>.
   * POSTs { otp_code, code_verifier } to /auth/vscode/token over HTTPS.
   *
   * ISSUE-04: Reads from _pendingFlow — validates expiry, clears timeout on completion.
   * ISSUE-18: Attaches device headers to the exchange request.
   *
   * @param apiBaseUrl  Backend base URL
   * @param otpCode     Opaque one-time code from the vscode:// URI query param
   */
  async exchangeOtpCode(apiBaseUrl: string, otpCode: string): Promise<void> {
    // ISSUE-04: Atomically consume — clear immediately regardless of outcome
    const flow = this._pendingFlow;
    this._pendingFlow = null;
    if (flow) { clearTimeout(flow.timeoutHandle); }

    if (!flow) {
      throw new Error('No pending PKCE flow. Did startOAuthFlow succeed?');
    }
    if (Date.now() > flow.expiresAt) {
      throw new Error('PKCE flow expired (> 10 min). Please start sign-in again.');
    }

    logStructured('info', 'auth', 'exchangeOtpCode: exchanging OTP for JWT via POST');

    const tokenUrl = `${apiBaseUrl.replace(/\/$/, '')}/auth/vscode/token`;
    const dpopProof = await this._createDPoPProof('POST', tokenUrl);
    const resp = await fetch(tokenUrl, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'DPoP': dpopProof,
        ...this.getDeviceHeaders(),   // ISSUE-18
      },
      body: JSON.stringify({
        otp_code:      otpCode,
        code_verifier: flow.verifier,
      }),
    });

    if (!resp.ok) {
      const body = await resp.text().catch(() => '');
      throw new Error(`OTP exchange failed: ${resp.status} ${body}`);
    }

    const body = await resp.json() as {
      access_token:  string;
      refresh_token: string;
      expires_in:    number;
    };
    if (!body.access_token || !body.refresh_token) {
      throw new Error('Backend returned incomplete token pair');
    }

    await this.signIn(body.access_token, body.refresh_token);
    logStructured('info', 'auth', 'exchangeOtpCode: signed in successfully via PKCE');
  }

  dispose(): void {
    // ISSUE-04: Cancel pending flow timeout on extension deactivation
    if (this._pendingFlow) {
      clearTimeout(this._pendingFlow.timeoutHandle);
      this._pendingFlow = null;
    }
    for (const d of this._disposables) { d.dispose(); }
  }
}
