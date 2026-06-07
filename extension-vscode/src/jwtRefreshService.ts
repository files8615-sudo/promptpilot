/**
 * JWT Auto-Refresh Service — VS Code Extension
 * ===============================================
 * Ensures no request ever fails due to an expired JWT.
 *
 * STRATEGY:
 *  - Pre-emptive refresh: refreshes T-60s before expiry
 *  - Reactive refresh: on 401 response, refresh then retry once
 *  - Background loop: checks token expiry every 30s
 *  - On refresh failure: triggers re-auth prompt (never silently fails)
 *
 * TOKEN LIFECYCLE:
 *   valid → [T-60s] pre-emptive refresh → valid
 *   valid → [T=0]   expiry → reactive refresh on next 401 → valid | re-auth
 *
 * SUPABASE INTEGRATION:
 *   Uses Supabase's refreshSession() for the actual token exchange.
 *   Compatible with the existing auth.ts pattern in the store.
 *
 * USAGE:
 *   import { jwtRefreshService } from './jwtRefreshService';
 *   // In extension activate():
 *   jwtRefreshService.start(supabaseClient, onReAuthRequired);
 *   // Before any API call:
 *   const token = await jwtRefreshService.getValidToken();
 */

import { createAbortScope, isAbortError, logStructured, raceWithAbort, stringifyError } from './reliability';

export interface JWTSession {
  access_token: string;
  refresh_token: string;
  expires_at: number;  // Unix timestamp (seconds)
  user: { id: string; email?: string };
}

type ReAuthCallback = () => void;

/** How many seconds before expiry to pre-emptively refresh. */
const REFRESH_AHEAD_SEC = 60;
/** How often to check token expiry (ms). */
const CHECK_INTERVAL_MS = 30_000;

class JWTRefreshService {
  private session: JWTSession | null = null;
  private refreshPromise: Promise<JWTSession | null> | null = null;
  private checkTimer: ReturnType<typeof setInterval> | null = null;
  private onReAuth: ReAuthCallback | null = null;
  private refreshAbortController: AbortController | null = null;
  // Injectable Supabase client (avoids tight coupling)
  private supabase: { auth: { refreshSession: () => Promise<{ data: { session: unknown } | null; error: unknown }> } } | null = null;

  /** Start the background refresh loop. */
  start(
    supabaseClient: JWTRefreshService['supabase'],
    onReAuthRequired: ReAuthCallback,
  ): void {
    this.supabase = supabaseClient;
    this.onReAuth = onReAuthRequired;
    this._startLoop();
  }

  /** Stop the service (e.g., on extension deactivate). */
  stop(): void {
    if (this.checkTimer !== null) {
      clearInterval(this.checkTimer);
      this.checkTimer = null;
    }
    this.refreshAbortController?.abort();
    this.refreshAbortController = null;
  }

  /** Set the current session (called after login or initial load). */
  setSession(session: JWTSession | null): void {
    this.session = session;
  }

  /**
   * Get a valid access token, refreshing if needed.
   * This is the ONLY function callers should use before making API requests.
   *
   * Returns undefined if the user needs to re-authenticate (never throws).
   */
  async getValidToken(): Promise<string | undefined> {
    if (!this.session) return undefined;

    // Check if token is expired or about to expire
    if (this._isExpiringSoon(this.session)) {
      const refreshed = await this._refresh(true);
      return refreshed?.access_token;
    }

    return this.session.access_token;
  }

  /**
   * Reactive refresh: call this on receiving a 401.
   * Returns new token or undefined (triggers re-auth prompt).
   */
  async handleUnauthorized(): Promise<string | undefined> {
    logStructured('info', 'jwtRefresh', '401 received; attempting reactive refresh');
    const refreshed = await this._refresh(true);
    if (!refreshed) {
      logStructured('warn', 'jwtRefresh', 'reactive refresh failed; re-auth required');
      return undefined;
    }
    return refreshed.access_token;
  }

  // ── Private ────────────────────────────────────────────────────────────────

  private _isExpiringSoon(session: JWTSession): boolean {
    const nowSec = Math.floor(Date.now() / 1000);
    return session.expires_at - nowSec < REFRESH_AHEAD_SEC;
  }

  private _startLoop(): void {
    if (this.checkTimer !== null) return;
    this.checkTimer = setInterval(async () => {
      if (!this.session) return;
      if (this._isExpiringSoon(this.session)) {
        logStructured('info', 'jwtRefresh', 'pre-emptive refresh triggered');
        try {
          await this._refresh(true);
        } catch (error) {
          logStructured('error', 'jwtRefresh', 'pre-emptive refresh failed', { error: stringifyError(error) });
        }
      }
    }, CHECK_INTERVAL_MS);
  }

  private async _refresh(notifyReAuth: boolean): Promise<JWTSession | null> {
    // Dedup concurrent refresh calls
    if (this.refreshPromise) {
      return this.refreshPromise;
    }

    this.refreshAbortController?.abort();
    this.refreshAbortController = new AbortController();

    this.refreshPromise = this._doRefresh(this.refreshAbortController.signal, notifyReAuth);
    try {
      const result = await this.refreshPromise;
      return result;
    } finally {
      this.refreshPromise = null;
      this.refreshAbortController = null;
    }
  }

  private async _doRefresh(signal: AbortSignal, notifyReAuth: boolean): Promise<JWTSession | null> {
    if (!this.supabase) return null;

    const scope = createAbortScope({ parent: signal, timeoutMs: 15_000, timeoutMessage: 'JWT refresh timed out' });

    try {
      const { data, error } = await raceWithAbort(this.supabase.auth.refreshSession(), scope.signal);
      if (error || !data?.session) {
        logStructured('warn', 'jwtRefresh', 'refresh failed', { error: stringifyError(error) });
        // Session is dead — require re-auth
        this.session = null;
        if (notifyReAuth) {
          this.onReAuth?.();
        }
        return null;
      }

      const raw = data.session as {
        access_token: string;
        refresh_token: string;
        expires_at?: number;
        expires_in?: number;
        user: { id: string; email?: string };
      };

      const expiresAt = raw.expires_at
        ?? Math.floor(Date.now() / 1000) + (raw.expires_in ?? 3600);

      const newSession: JWTSession = {
        access_token: raw.access_token,
        refresh_token: raw.refresh_token,
        expires_at: expiresAt,
        user: raw.user,
      };

      this.session = newSession;
      logStructured('info', 'jwtRefresh', 'token refreshed', { expiresAt: new Date(expiresAt * 1000).toISOString() });
      return newSession;
    } catch (err) {
      if (isAbortError(err)) {
        logStructured('debug', 'jwtRefresh', 'refresh aborted');
        return null;
      }
      logStructured('error', 'jwtRefresh', 'unexpected refresh error', { error: stringifyError(err) });
      this.session = null;
      if (notifyReAuth) {
        this.onReAuth?.();
      }
      return null;
    } finally {
      scope.cleanup();
    }
  }
}

/** Singleton JWT refresh service for the VS Code extension. */
export const jwtRefreshService = new JWTRefreshService();
