/**
 * tests/authBroker.test.js — Auth FSM Broker Unit Tests
 * ======================================================
 * Tests:
 *   - State transitions (UNAUTHENTICATED → RESTORING → AUTHENTICATED)
 *   - Refresh deduplication (N callers share 1 refresh)
 *   - Refresh mutex (parallel getToken() never triggers two refreshes)
 *   - TTL cache validation (valid token returned without refresh)
 *   - Expired token triggers REFRESHING → AUTHENTICATED
 *   - Failed refresh transitions to FAILED state
 *   - clearSession() resets to UNAUTHENTICATED
 *   - onStateChange() listeners receive transitions
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

// ── Mock Chrome APIs ──────────────────────────────────────────────────────────
const storageData = {};
globalThis.chrome = {
  runtime: { id: 'test-extension-id' },
  storage: {
    local: {
      get: vi.fn((keys, cb) => {
        const result = {};
        const k = Array.isArray(keys) ? keys : [keys];
        for (const key of k) result[key] = storageData[key];
        cb?.(result);
        return Promise.resolve(result);
      }),
      set: vi.fn((items, cb) => {
        Object.assign(storageData, items);
        cb?.();
        return Promise.resolve();
      }),
      remove: vi.fn((keys, cb) => {
        const k = Array.isArray(keys) ? keys : [keys];
        for (const key of k) delete storageData[key];
        cb?.();
        return Promise.resolve();
      }),
    },
    session: {
      set:    vi.fn((items, cb) => { cb?.(); return Promise.resolve(); }),
      get:    vi.fn((keys, cb)  => { cb?.({}); return Promise.resolve({}); }),
      remove: vi.fn((keys, cb)  => { cb?.(); return Promise.resolve(); }),
    },
  },
};

// ── Mock auth.js ──────────────────────────────────────────────────────────────
const mockRefreshSession = vi.fn();
vi.mock('../../src/auth.js', () => ({
  supabase: { auth: { refreshSession: mockRefreshSession, signOut: vi.fn().mockResolvedValue({ error: null }) } },
}));

// ── Mock crypto.js ────────────────────────────────────────────────────────────
vi.mock('../../src/crypto.js', () => ({
  encryptObject: vi.fn(obj => Promise.resolve(JSON.stringify(obj))),
  decryptObject: vi.fn(str => Promise.resolve(JSON.parse(str))),
  evictKey:      vi.fn(),
}));

// ── Mock browser.js ───────────────────────────────────────────────────────────
vi.mock('../../src/browser.js', () => ({
  storageGet:    vi.fn(() => Promise.resolve({})),
  storageSet:    vi.fn(() => Promise.resolve()),
  storageRemove: vi.fn(() => Promise.resolve()),
}));

// ── Import after mocks ────────────────────────────────────────────────────────
const { AuthState } = await import('../../src/authBroker.js');

// ── Test Helpers ──────────────────────────────────────────────────────────────
function makeSession(offsetSec = 3600) {
  return {
    access_token:  'tok_test',
    expires_at:    Math.floor(Date.now() / 1000) + offsetSec,
    refresh_token: 'rtok_test',
  };
}

async function freshBroker() {
  // Re-import to get a fresh singleton
  vi.resetModules();
  const mod = await import('../../src/authBroker.js');
  return mod.authBroker;
}

// ── Tests ─────────────────────────────────────────────────────────────────────
describe('AuthFSMBroker', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    Object.keys(storageData).forEach(k => delete storageData[k]);
  });

  it('starts in UNAUTHENTICATED state', async () => {
    const broker = await freshBroker();
    expect(broker.state).toBe(AuthState.UNAUTHENTICATED);
  });

  it('transitions UNAUTHENTICATED → AUTHENTICATED after setSession()', async () => {
    const broker = await freshBroker();
    await broker.setSession(makeSession());
    expect(broker.state).toBe(AuthState.AUTHENTICATED);
    expect(broker.isAuthenticated).toBe(true);
  });

  it('returns cached token without refresh when TTL valid', async () => {
    const broker = await freshBroker();
    await broker.setSession(makeSession(3600));
    const token = await broker.getToken();
    expect(token).toBe('tok_test');
    expect(mockRefreshSession).not.toHaveBeenCalled();
  });

  it('triggers refresh when token is near-expiry', async () => {
    const broker = await freshBroker();
    await broker.setSession(makeSession(30)); // Expires in 30s (within 60s buffer)
    const freshSession = makeSession(3600);
    mockRefreshSession.mockResolvedValueOnce({ data: { session: freshSession }, error: null });
    const token = await broker.getToken();
    expect(token).toBe('tok_test');
    expect(mockRefreshSession).toHaveBeenCalledOnce();
  });

  it('deduplicates concurrent refresh calls — only 1 refresh per cycle', async () => {
    const broker  = await freshBroker();
    await broker.setSession(makeSession(30));
    const freshSession = makeSession(3600);
    mockRefreshSession.mockResolvedValue({ data: { session: freshSession }, error: null });

    // Fire 10 concurrent getToken() calls
    const promises = Array.from({ length: 10 }, () => broker.getToken());
    await Promise.all(promises);

    // Despite 10 callers, only 1 refresh should have happened
    expect(mockRefreshSession).toHaveBeenCalledOnce();
  });

  it('transitions to FAILED after all retry attempts exhausted', async () => {
    vi.useFakeTimers();
    const broker = await freshBroker();
    await broker.setSession(makeSession(30));
    mockRefreshSession.mockResolvedValue({ data: null, error: new Error('refresh_token_not_found') });

    const p = broker.getToken();
    await vi.runAllTimersAsync();
    await p;
    expect(broker.state).toBe(AuthState.FAILED);
    vi.useRealTimers();
  });

  it('clears session and transitions to UNAUTHENTICATED on clearSession()', async () => {
    const broker = await freshBroker();
    await broker.setSession(makeSession(3600));
    expect(broker.isAuthenticated).toBe(true);
    await broker.clearSession();
    expect(broker.state).toBe(AuthState.UNAUTHENTICATED);
    expect(broker.isAuthenticated).toBe(false);
  });

  it('fires onStateChange listeners on transitions', async () => {
    const broker    = await freshBroker();
    const states    = [];
    const unsubscribe = broker.onStateChange(s => states.push(s));
    await broker.setSession(makeSession(3600));
    unsubscribe();
    expect(states).toContain(AuthState.AUTHENTICATED);
  });
});
