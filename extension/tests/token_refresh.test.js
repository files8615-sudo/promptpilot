/**
 * token_refresh.test.js
 */

import { beforeEach, afterEach, describe, expect, it, vi } from "vitest";

const EXPIRED_JWT = "expired-token-xyz";
const FRESH_JWT = "fresh-token-abc";

const EXPIRED_SESSION = {
  access_token: EXPIRED_JWT,
  expires_at: Math.floor(Date.now() / 1000) - 10,
  user: { id: "user-123" }
};

const FRESH_SESSION = {
  access_token: FRESH_JWT,
  expires_at: Math.floor(Date.now() / 1000) + 3600,
  user: { id: "user-123" }
};

describe("Token Expiration Handling", () => {
  let supabaseMock;

  beforeEach(async () => {
    vi.resetModules();
    vi.clearAllMocks();
    
    vi.stubEnv("VITE_SUPABASE_URL", "https://test.supabase.co");
    vi.stubEnv("VITE_SUPABASE_ANON_KEY", "anon-key-test");

    supabaseMock = {
      auth: {
        refreshSession: vi.fn().mockResolvedValue({ data: { session: FRESH_SESSION }, error: null }),
        signInWithPassword: vi.fn().mockResolvedValue({ data: { session: EXPIRED_SESSION }, error: null }),
        signOut: vi.fn().mockResolvedValue({ error: null }),
        onAuthStateChange: vi.fn(() => ({
          data: { subscription: { unsubscribe: vi.fn() } },
        })),
      }
    };

    vi.doMock("@supabase/supabase-js", () => ({
      createClient: vi.fn(() => supabaseMock),
    }));

    globalThis.fetch = vi.fn().mockImplementation((url, options) => {
        const authHeader = options.headers?.["Authorization"];
        if (authHeader === `Bearer ${EXPIRED_JWT}`) {
            return Promise.resolve({
                ok: false,
                status: 401,
                text: () => Promise.resolve("Unauthorized: Token expired"),
                json: () => Promise.resolve({ error: "Unauthorized" })
            });
        }
        return Promise.resolve({
            ok: true,
            status: 200,
            json: () => Promise.resolve({ best_prompt: "Fresh response" })
        });
    });

    globalThis.chrome = {
      runtime: { sendMessage: vi.fn() },
      storage: {
        local: {
          get: vi.fn((keys, cb) => cb({})),
          set: vi.fn((items, cb) => cb?.()),
        }
      },
      tabs: { query: vi.fn((q, cb) => cb([])) }
    };
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("proactively refreshes token before API call if session is expired", async () => {
    const { useStore } = await import("../src/store.js");
    const store = useStore.getState();
    
    // Set an expired session in store and inMemorySession (via auth.js logic)
    const { signIn } = await import("../src/auth.js");
    const activeSession = await signIn("test@example.com", "pwd");
    store.session = activeSession;
    
    expect(store.session?.access_token).toBe(EXPIRED_JWT);

    await store.handleAnalyze({ raw_prompt: "Test prompt", mode: "pro" });

    // Verify it refreshed
    expect(supabaseMock.auth.refreshSession).toHaveBeenCalled();
    expect(useStore.getState().session?.access_token).toBe(FRESH_JWT);
    expect(useStore.getState().analysisResult?.best_prompt).toBe("Fresh response");
  });

  it("handles 401 response by attempting a refresh and retry", async () => {
    const { useStore } = await import("../src/store.js");
    const store = useStore.getState();
    
    // Manually force an expired session that the Proactive check might miss 
    // (e.g. expires exactly after check).
    // To simulate this, we'll mock refreshAndGetSession to return the EXPIRED one first time.
    const auth = await import("../src/auth.js");
    vi.spyOn(auth, 'refreshAndGetSession')
      .mockResolvedValueOnce(EXPIRED_SESSION) // First call (proactive) returns expired
      .mockResolvedValueOnce(FRESH_SESSION);   // Second call (reactive retry) returns fresh

    await store.handleAnalyze({ raw_prompt: "Test prompt", mode: "pro" });

    expect(useStore.getState().session?.access_token).toBe(FRESH_JWT);
    expect(useStore.getState().error).toBe("");
  });
});
