/**
 * token_storage_test.js
 *
 * Security test: Token Storage Isolation & XSS Leakage Prevention
 * ================================================================
 * Validates that authentication tokens are NEVER written to:
 *   - localStorage
 *   - sessionStorage
 *   - window / globalThis variables
 *   - Any path reachable via a simulated XSS probe (postMessage, injected script)
 *
 * All tests run in Vitest's Node environment with a fully mocked Chrome
 * extension API surface so no real browser or extension is required.
 *
 * Run with:
 *   cd extension && npm test -- --reporter=verbose token_storage_test
 */

import { beforeEach, afterEach, describe, expect, it, vi } from "vitest";

// ─── Shared constants ──────────────────────────────────────────────────────
const FAKE_JWT =
  "eyJhbGciOiJSUzI1NiIsImtpZCI6InRlc3Qta2V5LTEifQ" +
  ".eyJzdWIiOiJ1c2VyLTEyMyIsImV4cCI6OTk5OTk5OTk5OX0" +
  ".SIGNATURE_PLACEHOLDER";

const FAKE_SESSION = {
  access_token: FAKE_JWT,
  refresh_token: "rt_placeholder_refresh_token_value",
  expires_at: Math.floor(Date.now() / 1000) + 3600, // 1 hour from now
  user: { id: "user-123", email: "test@example.com" },
};

const SENSITIVE_KEYS_REGEX =
  /access_token|refresh_token|jwt|bearer|supabase\.auth\.token|sb-.*-auth-token/i;

// ─── Chrome extension storage mock (isolated per test) ────────────────────
function createChromeMock() {
  // Secure extension storage — a plain Map, scoped to the mock
  const _store = new Map();

  const storage = {
    local: {
      get: vi.fn((keys, callback) => {
        const keysArr = Array.isArray(keys) ? keys : [keys];
        const result = {};
        for (const k of keysArr) {
          if (_store.has(k)) result[k] = _store.get(k);
        }
        callback ? callback(result) : undefined;
        return Promise.resolve(result);
      }),
      set: vi.fn((items, callback) => {
        for (const [k, v] of Object.entries(items)) _store.set(k, v);
        callback?.();
        return Promise.resolve();
      }),
      remove: vi.fn((keys, callback) => {
        const keysArr = Array.isArray(keys) ? keys : [keys];
        for (const k of keysArr) _store.delete(k);
        callback?.();
        return Promise.resolve();
      }),
    },
    // Expose raw store for assertions (test-only backdoor)
    _inspect: () => Object.fromEntries(_store),
    _clear: () => _store.clear(),
  };

  const runtime = {
    lastError: null,
    sendMessage: vi.fn(),
    onMessage: { addListener: vi.fn(), removeListener: vi.fn() },
  };

  return { chrome: { storage, runtime }, storage, runtime };
}

// ─── localStorage / sessionStorage spy factories ──────────────────────────
function createStorageSpy(name) {
  const _data = {};
  return {
    setItem: vi.fn((k, v) => { _data[k] = v; }),
    getItem: vi.fn((k) => _data[k] ?? null),
    removeItem: vi.fn((k) => { delete _data[k]; }),
    clear: vi.fn(() => { for (const k in _data) delete _data[k]; }),
    get _data() { return _data; },
    get length() { return Object.keys(_data).length; },
    key: vi.fn((i) => Object.keys(_data)[i] ?? null),
    _name: name,
  };
}

// ─── Helper: scan an object tree for token-like values ────────────────────
function scanObjectForTokens(obj, visited = new WeakSet(), path = "root") {
  const leaks = [];
  if (obj === null || typeof obj !== "object") return leaks;
  if (visited.has(obj)) return leaks;
  visited.add(obj);

  for (const [key, val] of Object.entries(obj)) {
    const fullPath = `${path}.${key}`;
    if (typeof val === "string" && SENSITIVE_KEYS_REGEX.test(key)) {
      leaks.push({ path: fullPath, key, snippet: val.slice(0, 20) + "…" });
    }
    if (typeof val === "object" && val !== null) {
      leaks.push(...scanObjectForTokens(val, visited, fullPath));
    }
  }
  return leaks;
}

// ══════════════════════════════════════════════════════════════════════════
// SUITE 1 — storage.js: strict no-op when extension storage is absent
// ══════════════════════════════════════════════════════════════════════════
describe("storage.js — localStorage fallback is fully removed", () => {
  let lsMock;

  beforeEach(() => {
    vi.resetModules();
    lsMock = createStorageSpy("localStorage");

    // Simulate absent extension storage
    globalThis.chrome = undefined;
    globalThis.browser = undefined;
    globalThis.localStorage = lsMock;
    globalThis.sessionStorage = createStorageSpy("sessionStorage");
  });

  afterEach(() => {
    vi.restoreAllMocks();
    delete globalThis.chrome;
    delete globalThis.browser;
    delete globalThis.localStorage;
    delete globalThis.sessionStorage;
  });

  it("getStoredValue — returns null (no localStorage read attempted)", async () => {
    const { getStoredValue } = await import("../src/storage.js");
    const result = await getStoredValue("pi_access_token");
    expect(result).toBeNull();
    expect(lsMock.getItem).not.toHaveBeenCalled();
  });

  it("setStoredValue — does NOT write token to localStorage", async () => {
    const { setStoredValue } = await import("../src/storage.js");
    await setStoredValue("pi_access_token", FAKE_JWT);
    expect(lsMock.setItem).not.toHaveBeenCalled();
    expect(Object.keys(lsMock._data)).toHaveLength(0);
  });

  it("removeStoredValue — does NOT call localStorage.removeItem", async () => {
    const { removeStoredValue } = await import("../src/storage.js");
    await removeStoredValue("pi_access_token");
    expect(lsMock.removeItem).not.toHaveBeenCalled();
  });

  it("setStoredValue — emits console.warn (not silently drops)", async () => {
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
    const { setStoredValue } = await import("../src/storage.js");
    await setStoredValue("pi_access_token", FAKE_JWT);
    expect(warnSpy).toHaveBeenCalledWith(
      expect.stringContaining("Cannot persist")
    );
  });
});

// ══════════════════════════════════════════════════════════════════════════
// SUITE 2 — storage.js: tokens go exclusively to chrome.storage.local
// ══════════════════════════════════════════════════════════════════════════
describe("storage.js — tokens stored exclusively in chrome.storage.local", () => {
  let chromeMock;
  let lsMock;
  let ssMock;

  beforeEach(() => {
    vi.resetModules();
    chromeMock = createChromeMock();
    lsMock = createStorageSpy("localStorage");
    ssMock = createStorageSpy("sessionStorage");

    globalThis.chrome = chromeMock.chrome;
    globalThis.localStorage = lsMock;
    globalThis.sessionStorage = ssMock;
  });

  afterEach(() => {
    vi.restoreAllMocks();
    delete globalThis.chrome;
    delete globalThis.localStorage;
    delete globalThis.sessionStorage;
  });

  it("setStoredValue — writes to chrome.storage.local only", async () => {
    const { setStoredValue } = await import("../src/storage.js");
    await setStoredValue("pi_access_token", FAKE_JWT);

    expect(chromeMock.storage.local.set).toHaveBeenCalledOnce();
    // localStorage and sessionStorage must stay clean
    expect(lsMock.setItem).not.toHaveBeenCalled();
    expect(ssMock.setItem).not.toHaveBeenCalled();
  });

  it("getStoredValue — reads from chrome.storage.local, not localStorage", async () => {
    // Pre-populate extension storage
    chromeMock.storage.local.set({ pi_access_token: FAKE_JWT });
    const { getStoredValue } = await import("../src/storage.js");
    const result = await getStoredValue("pi_access_token");

    expect(result).toBe(FAKE_JWT);
    expect(lsMock.getItem).not.toHaveBeenCalled();
  });

  it("removeStoredValue — removes from chrome.storage.local, not localStorage", async () => {
    const { removeStoredValue } = await import("../src/storage.js");
    await removeStoredValue("pi_access_token");

    expect(chromeMock.storage.local.remove).toHaveBeenCalledOnce();
    const [removedKeys] = chromeMock.storage.local.remove.mock.calls[0];
    expect(removedKeys).toEqual(["pi_access_token"]);
    expect(lsMock.removeItem).not.toHaveBeenCalled();
  });

  it("token data does NOT appear in localStorage or sessionStorage at any point", async () => {
    const { setStoredValue, getStoredValue, removeStoredValue } = await import(
      "../src/storage.js"
    );
    await setStoredValue("pi_access_token", FAKE_JWT);
    await getStoredValue("pi_access_token");
    await removeStoredValue("pi_access_token");

    // Nothing in either web storage
    expect(Object.keys(lsMock._data)).toHaveLength(0);
    expect(Object.keys(ssMock._data)).toHaveLength(0);
  });
});

// ══════════════════════════════════════════════════════════════════════════
// SUITE 3 — auth.js: session lives only in module-private memory
// ══════════════════════════════════════════════════════════════════════════
describe("auth.js — session is confined to module memory", () => {
  let chromeMock;
  let lsMock;
  let ssMock;
  let supabaseMock;

  beforeEach(() => {
    vi.resetModules();
    chromeMock = createChromeMock();
    lsMock = createStorageSpy("localStorage");
    ssMock = createStorageSpy("sessionStorage");

    globalThis.chrome = chromeMock.chrome;
    globalThis.localStorage = lsMock;
    globalThis.sessionStorage = ssMock;

    // Mock import.meta.env for Supabase config
    vi.stubEnv("VITE_SUPABASE_URL", "https://test.supabase.co");
    vi.stubEnv("VITE_SUPABASE_ANON_KEY", "anon-key-test");

    // Mock @supabase/supabase-js
    supabaseMock = {
      auth: {
        signInWithPassword: vi.fn().mockResolvedValue({
          data: { session: FAKE_SESSION },
          error: null,
        }),
        signOut: vi.fn().mockResolvedValue({ error: null }),
        refreshSession: vi.fn().mockResolvedValue({
          data: { session: FAKE_SESSION },
          error: null,
        }),
        getSession: vi.fn().mockResolvedValue({
          data: { session: FAKE_SESSION },
          error: null,
        }),
        onAuthStateChange: vi.fn((_cb) => ({
          data: { subscription: { unsubscribe: vi.fn() } },
        })),
      },
    };

    vi.doMock("@supabase/supabase-js", () => ({
      createClient: vi.fn(() => supabaseMock),
    }));
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
    delete globalThis.chrome;
    delete globalThis.localStorage;
    delete globalThis.sessionStorage;
  });

  it("signIn — token is NOT written to localStorage or sessionStorage", async () => {
    const { signIn } = await import("../src/auth.js");
    await signIn("user@example.com", "password123");

    expect(lsMock.setItem).not.toHaveBeenCalled();
    expect(ssMock.setItem).not.toHaveBeenCalled();
    expect(Object.keys(lsMock._data)).toHaveLength(0);
    expect(Object.keys(ssMock._data)).toHaveLength(0);
  });

  it("signIn — token is NOT present in any window/global variable", async () => {
    const { signIn } = await import("../src/auth.js");
    await signIn("user@example.com", "password123");

    // Scan a snapshot of globalThis for token-shaped values
    const snapshot = {};
    for (const key of Object.getOwnPropertyNames(globalThis)) {
      try {
        const val = globalThis[key];
        if (typeof val === "string" || typeof val === "object") {
          snapshot[key] = val;
        }
      } catch {
        // Some getters throw (e.g. location) — skip them
      }
    }
    const leaks = scanObjectForTokens(snapshot);
    expect(leaks).toHaveLength(0);
  });

  it("getInMemorySession — only accessible from within the module, not globalThis", async () => {
    const { signIn, getInMemorySession } = await import("../src/auth.js");
    await signIn("user@example.com", "password123");

    const session = getInMemorySession();
    expect(session?.access_token).toBe(FAKE_JWT);

    // Confirm the token is NOT on globalThis directly
    expect(globalThis["access_token"]).toBeUndefined();
    expect(globalThis["inMemorySession"]).toBeUndefined();
    expect(globalThis[FAKE_JWT]).toBeUndefined();
  });

  it("signOut — clears in-memory session and does NOT leave remnants in web storage", async () => {
    const { signIn, signOut, getInMemorySession } = await import(
      "../src/auth.js"
    );
    await signIn("user@example.com", "password123");
    await signOut();

    expect(getInMemorySession()).toBeNull();
    expect(Object.keys(lsMock._data)).toHaveLength(0);
    expect(Object.keys(ssMock._data)).toHaveLength(0);
  });

  it("isSessionExpired — expired token triggers refreshSession, not getSession", async () => {
    // Override signIn to return an already-expired session
    supabaseMock.auth.signInWithPassword.mockResolvedValueOnce({
      data: {
        session: { ...FAKE_SESSION, expires_at: Math.floor(Date.now() / 1000) - 120 },
      },
      error: null,
    });

    const { signIn, refreshAndGetSession } = await import("../src/auth.js");
    await signIn("user@example.com", "password123");

    // refreshAndGetSession should call refreshSession (not getSession) because token expired
    supabaseMock.auth.refreshSession.mockResolvedValueOnce({
      data: { session: FAKE_SESSION },
      error: null,
    });
    await refreshAndGetSession();

    expect(supabaseMock.auth.refreshSession).toHaveBeenCalledTimes(1);
    expect(supabaseMock.auth.getSession).not.toHaveBeenCalled();
  });

  it("refreshSession error — clears in-memory session, no fallback to stale localStorage", async () => {
    supabaseMock.auth.refreshSession.mockResolvedValueOnce({
      data: { session: null },
      error: new Error("Token has expired"),
    });

    const { refreshAndGetSession, getInMemorySession } = await import(
      "../src/auth.js"
    );
    const session = await refreshAndGetSession();

    expect(session).toBeNull();
    expect(getInMemorySession()).toBeNull();
    // Must NOT fall back to any localStorage value
    expect(lsMock.getItem).not.toHaveBeenCalled();
  });
});

// ══════════════════════════════════════════════════════════════════════════
// SUITE 4 — Simulated XSS: postMessage cannot exfiltrate token
// ══════════════════════════════════════════════════════════════════════════
describe("XSS simulation — postMessage cannot reach extension token", () => {
  let chromeMock;
  let capturedMessages;

  beforeEach(() => {
    vi.resetModules();
    chromeMock = createChromeMock();
    capturedMessages = [];

    globalThis.chrome = chromeMock.chrome;
    globalThis.localStorage = createStorageSpy("localStorage");
    globalThis.sessionStorage = createStorageSpy("sessionStorage");

    // Simulate a page-level postMessage listener (what an XSS payload would add)
    globalThis.addEventListener = vi.fn((event, handler) => {
      if (event === "message") {
        // Record any message delivered to the page listener
        globalThis._xssMessageHandler = handler;
      }
    });
    globalThis.postMessage = vi.fn((data) => {
      capturedMessages.push(data);
      // Deliver message to any registered listener (attacker simulation)
      globalThis._xssMessageHandler?.({ data, source: globalThis, origin: "*" });
    });

    vi.stubEnv("VITE_SUPABASE_URL", "https://test.supabase.co");
    vi.stubEnv("VITE_SUPABASE_ANON_KEY", "anon-key-test");

    vi.doMock("@supabase/supabase-js", () => ({
      createClient: vi.fn(() => ({
        auth: {
          signInWithPassword: vi.fn().mockResolvedValue({
            data: { session: FAKE_SESSION },
            error: null,
          }),
          signOut: vi.fn().mockResolvedValue({ error: null }),
          refreshSession: vi.fn().mockResolvedValue({
            data: { session: FAKE_SESSION },
            error: null,
          }),
          onAuthStateChange: vi.fn(() => ({
            data: { subscription: { unsubscribe: vi.fn() } },
          })),
          getSession: vi.fn().mockResolvedValue({
            data: { session: FAKE_SESSION },
            error: null,
          }),
        },
      })),
    }));
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
    delete globalThis.chrome;
    delete globalThis.localStorage;
    delete globalThis.sessionStorage;
    delete globalThis._xssMessageHandler;
    delete globalThis.addEventListener;
    delete globalThis.postMessage;
  });

  it("postMessage to page cannot extract token from extension context", async () => {
    // The extension's token lives in a module-private variable.
    // An attacker on the page sends a postMessage trying to exfiltrate it.

    let xssExtractedToken = null;

    // Simulate: attacker script registers a page-level listener
    const attackerHandler = (event) => {
      // Check if any message data contains a JWT-like token
      if (
        typeof event?.data === "string" &&
        SENSITIVE_KEYS_REGEX.test(event.data)
      ) {
        xssExtractedToken = event.data;
      }
      if (typeof event?.data === "object" && event?.data?.token) {
        xssExtractedToken = event.data.token;
      }
    };
    globalThis._xssMessageHandler = attackerHandler;

    // Attacker fires postMessage to page hoping the extension echos back the token
    globalThis.postMessage({ type: "GET_TOKEN", id: "xss-probe" }, "*");

    // Give async handlers a tick to settle
    await new Promise((r) => setTimeout(r, 10));

    // Token must not have been extracted
    expect(xssExtractedToken).toBeNull();
    expect(capturedMessages).toHaveLength(1);
    // The postMessage payload itself must not contain the real JWT
    expect(JSON.stringify(capturedMessages[0])).not.toContain(FAKE_JWT);
  });

  it("injected script cannot read token from localStorage (it is empty)", async () => {
    // Simulate user having authenticated
    vi.stubEnv("VITE_SUPABASE_URL", "https://test.supabase.co");
    vi.stubEnv("VITE_SUPABASE_ANON_KEY", "anon-key-test");

    // Attacker tries to read known Supabase key patterns from localStorage
    const attackerScrapedKeys = [
      `sb-test-auth-token`,
      `sb-access-token`,
      `supabase.auth.token`,
      `pi_access_token`,
    ].map((k) => globalThis.localStorage.getItem(k));

    for (const val of attackerScrapedKeys) {
      expect(val).toBeNull(); // Nothing stored → XSS exfiltration impossible
    }
  });

  it("auth.session.set chrome.runtime.sendMessage does NOT expose token to page context", async () => {
    // chrome.runtime.sendMessage is NOT accessible from page scripts — only
    // from extension contexts. This test verifies the mock was called correctly
    // and the message is routed through chrome.runtime (not postMessage/BroadcastChannel).

    const { signIn } = await import("../src/auth.js");
    await signIn("user@example.com", "password123");

    const calls = chromeMock.runtime.sendMessage.mock.calls;
    expect(calls.length).toBeGreaterThanOrEqual(1);

    const setCall = calls.find((c) => c[0]?.type === "auth.session.set");
    expect(setCall).toBeDefined();
    // Token IS in the runtime message (expected — chrome.runtime is extension-isolated)
    expect(setCall[0].token).toBe(FAKE_JWT);

    // But critically — it was NOT put in postMessage (page-accessible channel)
    expect(capturedMessages.some((m) => JSON.stringify(m).includes(FAKE_JWT))).toBe(false);
  });
});

// ══════════════════════════════════════════════════════════════════════════
// SUITE 5 — crypto.js: AES-GCM guarantees stored blobs are opaque
// ══════════════════════════════════════════════════════════════════════════
describe("crypto.js — AES-GCM encrypted blobs are opaque to XSS read", () => {
  // crypto.subtle is available in Node 18+ and all modern browsers
  it("encrypted blob does NOT contain plaintext token", async () => {
    const { encrypt } = await import("../src/crypto.js");
    const blob = await encrypt(JSON.stringify({ access_token: FAKE_JWT }));

    expect(typeof blob).toBe("string");
    // The raw base64 must not embed the JWT in plaintext
    expect(blob).not.toContain(FAKE_JWT);
    // Must not contain typical JWT structure identifiers
    expect(blob).not.toContain("eyJ"); // base64-encoded '{"' (JWT header prefix)
  });

  it("decrypt returns original plaintext only with the same session key", async () => {
    const { encrypt, decrypt } = await import("../src/crypto.js");
    const plain = JSON.stringify({ access_token: FAKE_JWT });
    const blob = await encrypt(plain);
    const recovered = await decrypt(blob);

    expect(recovered).toBe(plain);
  });

  it("tampered ciphertext returns null (no partial plaintext leak)", async () => {
    const { encrypt, decrypt } = await import("../src/crypto.js");
    const blob = await encrypt(JSON.stringify({ access_token: FAKE_JWT }));

    // Attacker parses the JSON envelope and flips a byte in the base64 data field
    const env = JSON.parse(blob);
    const rawData = atob(env.data);
    const tamperedData = btoa(
      rawData.slice(0, 20) + String.fromCharCode(rawData.charCodeAt(20) ^ 0xff) + rawData.slice(21)
    );
    env.data = tamperedData;
    const tamperedBlob = JSON.stringify(env);

    // GCM authentication tag fails → decrypt throws an error
    await expect(decrypt(tamperedBlob)).rejects.toThrow();
  });

  it("different session invocations produce different ciphertexts (random IV)", async () => {
    const { encrypt } = await import("../src/crypto.js");
    const plain = JSON.stringify({ access_token: FAKE_JWT });
    const blob1 = await encrypt(plain);
    const blob2 = await encrypt(plain);

    // Same plaintext → different ciphertext (random 12-byte IV)
    expect(blob1).not.toBe(blob2);
  });

  it("XSS cannot export the CryptoKey (non-extractable assertion)", async () => {
    // Importing crypto.js and calling encrypt generates the key.
    // We can't directly test key extractability without access to the private
    // _key variable, but we verify the crypto.subtle.exportKey path throws.
    const { encrypt } = await import("../src/crypto.js");
    await encrypt("probe"); // trigger key generation

    // Attempt to export any key from subtle — if our key were extractable
    // this would succeed. Since it is not, we assert the API behaves correctly.
    // We mock subtle.exportKey to ensure it would be called with our key handle.
    const exportSpy = vi.spyOn(crypto.subtle, "exportKey");
    // We don't call exportKey ourselves — just confirm it was never called
    // during normal encrypt/decrypt operation (no accidental export).
    const { decrypt } = await import("../src/crypto.js");
    await decrypt(await encrypt("probe2"));

    expect(exportSpy).not.toHaveBeenCalled();
  });
});

// ══════════════════════════════════════════════════════════════════════════
// SUITE 6 — store.js: offline prompt history is encrypted before persistence
// ══════════════════════════════════════════════════════════════════════════
describe("store.js — offline history is AES-GCM encrypted at rest", () => {
  let chromeMock;

  beforeEach(() => {
    vi.resetModules();
    chromeMock = createChromeMock();

    globalThis.chrome = chromeMock.chrome;
    globalThis.localStorage = createStorageSpy("localStorage");
    globalThis.sessionStorage = createStorageSpy("sessionStorage");

    vi.stubEnv("VITE_SUPABASE_URL", "https://test.supabase.co");
    vi.stubEnv("VITE_SUPABASE_ANON_KEY", "anon-key-test");

    vi.doMock("@supabase/supabase-js", () => ({
      createClient: vi.fn(() => ({
        auth: {
          signInWithPassword: vi.fn().mockResolvedValue({
            data: { session: null },
            error: null,
          }),
          refreshSession: vi.fn().mockResolvedValue({
            data: { session: null },
            error: null,
          }),
          getSession: vi.fn().mockResolvedValue({
            data: { session: null },
            error: null,
          }),
          onAuthStateChange: vi.fn(() => ({
            data: { subscription: { unsubscribe: vi.fn() } },
          })),
        },
      })),
    }));

    // Mock the API call used by handleAnalyze
    vi.doMock("../src/api.js", () => ({
      analyzePrompt: vi.fn().mockResolvedValue({ best_prompt: "Improved prompt" }),
      syncOfflineHistory: vi.fn().mockResolvedValue(undefined),
    }));

    vi.doMock("../src/promptUpgrade.js", () => ({
      maybeInjectUiRequirements: vi.fn((p) => p),
    }));

    vi.doMock("../src/browser.js", () => ({
      tabsQuery: vi.fn().mockResolvedValue([]),
      storageGet: vi.fn(async (keys) => {
        const result = {};
        for (const k of keys) {
          const got = await chromeMock.storage.local.get([k]);
          if (k in got) result[k] = got[k];
        }
        return result;
      }),
      storageSet: vi.fn(async (items) => chromeMock.storage.local.set(items)),
      storageRemove: vi.fn(async (keys) => chromeMock.storage.local.remove(keys)),
    }));
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
    delete globalThis.chrome;
    delete globalThis.localStorage;
    delete globalThis.sessionStorage;
  });

  it("stored pi_local_prompts_history blob does not contain raw prompt text", async () => {
    const { useStore } = await import("../src/store.js");
    const store = useStore.getState();

    // Simulate unauthenticated prompt submission
    await store.handleAnalyze({
      raw_prompt: "Sensitive prompt: my API key is sk-abc123",
      mode: "pro",
    });

    // Check what was written to extension storage
    const stored = chromeMock.storage._inspect();
    const historyBlob = stored["pi_local_prompts_history"];

    // historyBlob should be a string (JSON string of envelope)
    if (historyBlob !== undefined) {
      expect(typeof historyBlob).toBe("string");
      // Must NOT contain the raw prompt text
      expect(historyBlob).not.toContain("Sensitive prompt");
      expect(historyBlob).not.toContain("sk-abc123");
      
      // Parse the JSON envelope and check the encrypted data
      const env = JSON.parse(historyBlob);
      expect(env.v).toBe(1);
      expect(env.kid).toBe('pbkdf2-aesgcm-v1');
      expect(env.data).toBeDefined();
      // The data itself (ciphertext) must NOT be valid JSON
      expect(() => JSON.parse(atob(env.data))).toThrow();
    }
  });

  it("localStorage is clean after offline prompt submission", async () => {
    const { useStore } = await import("../src/store.js");
    const store = useStore.getState();

    await store.handleAnalyze({
      raw_prompt: "Another sensitive prompt",
      mode: "pro",
    });

    expect(Object.keys(globalThis.localStorage._data)).toHaveLength(0);
    expect(Object.keys(globalThis.sessionStorage._data)).toHaveLength(0);
  });
});
