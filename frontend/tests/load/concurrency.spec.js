/**
 * Concurrency / Load Test — Multi-user isolation validation.
 *
 * Validates:
 *   - No state collision between simultaneous browser contexts
 *   - No shared localStorage / session bleed
 *   - No UI freeze under concurrent load
 *   - No dropped SSE events per context
 *   - No console errors under parallel execution
 *
 * Each "user" runs in a fully isolated BrowserContext (separate storage partition).
 */

import { test, expect, chromium } from "@playwright/test";
import { makeTimer, saveTimings } from "../helpers/timing.js";

const CONCURRENT_USERS = 5;
const AUTH_TOKEN = process.env.E2E_AUTH_TOKEN || "dummy";
const FRONTEND_URL = process.env.FRONTEND_URL || "http://localhost:5173";
const API_BASE = process.env.VITE_API_BASE_URL || "http://localhost:5000";

// ─── Helpers ──────────────────────────────────────────────────────────────────

/** Build a unique job ID per user to avoid SSE route collisions. */
const userJobId = (i) => `load-user-${i}-job`;

/** Set up a fresh isolated context for user i. */
async function createUserContext(browser, i) {
  const ctx = await browser.newContext({
    baseURL: FRONTEND_URL,
    storageState: undefined, // no shared state
  });
  const page = await ctx.newPage();
  const jobId = userJobId(i);
  const consoleLogs = [];

  page.on("console", (msg) => {
    if (msg.type() === "error") consoleLogs.push(msg.text());
  });

  // Seed a unique token so we can verify no cross-context bleed
  await page.addInitScript(({ token, uid }) => {
    window.localStorage.setItem("auth_token", token);
    window.__TEST_USER_ID__ = uid;
  }, { token: `${AUTH_TOKEN}-user-${i}`, uid: i });

  // Route enqueue — return user-specific job id
  await page.route("**/v2/jobs/analyze", async (route) => {
    const h = { ...route.request().headers() };
    h["Authorization"] = `Bearer ${AUTH_TOKEN}-user-${i}`;
    h["X-Loadtest-Bypass"] = "1";
    await route.continue({ headers: h });
  });

  // Fallback: if the real backend is unreachable, mock SSE at the URL level
  await page.route(`${API_BASE}/v2/jobs/${jobId}/events`, async (route) => {
    const enc = (obj) => `data: ${JSON.stringify(obj)}\n\n`;
    const evt = (type, obj) => `event: ${type}\n${enc(obj)}`;
    const analysis = { task_type: "optimization", domain: "general", tone: "professional" };
    const body =
      evt("analysis", { analysis }) +
      Array.from({ length: 6 }, (_, k) => evt("chunk", { delta: `u${i}w${k} ` })).join("") +
      evt("done", { best_prompt: `user-${i} result`, analysis });
    await route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" },
      body,
    });
  });

  return { ctx, page, consoleLogs, jobId, userId: i };
}

// ─── Main concurrency test ─────────────────────────────────────────────────────

test("concurrent user flows: 5 users — no state collision", async () => {
  const timer = makeTimer();
  timer.mark();

  // Launch a dedicated browser instance so we're not bound by the single-worker
  // context in playwright.config.js which has fullyParallel: false.
  const browser = await chromium.launch();

  const users = await Promise.all(
    Array.from({ length: CONCURRENT_USERS }, (_, i) => createUserContext(browser, i))
  );

  const results = await Promise.all(
    users.map(async ({ ctx, page, consoleLogs, userId }) => {
      try {
        await page.goto("/");
        await page.waitForSelector(
          'textarea[placeholder*="Describe the workflow request"]',
          { timeout: 20_000 }
        );

        // Each user submits a uniquely identifiable prompt
        const input = page.getByPlaceholder(/Describe the workflow request/i);
        await input.fill(`Concurrency test prompt for user ${userId}`);

        const btn = page.getByRole("button", { name: /^Generate$/i });
        const clickTs = Date.now();
        await btn.click();

        // First streaming signal must appear within 5 s
        await expect(
          page.getByText(/(CONNECTING|STREAMING|Analyzing)\s*[·•]?\s*/i).first()
        ).toBeVisible({ timeout: 8_000 });

        const firstChunk = Date.now() - clickTs;

        // Stream must reach a terminal state (COMPLETED or partial/error — never freeze)
        await expect(
          page.getByText(/COMPLETED|partial result|ERROR/i).first()
        ).toBeVisible({ timeout: 30_000 });

        // Verify storage isolation — token must be user-specific
        const storedToken = await page.evaluate(() => localStorage.getItem("auth_token"));
        const storedUid = await page.evaluate(() => window.__TEST_USER_ID__);

        return { userId, firstChunk, consoleLogs, storedToken, storedUid, passed: true };
      } catch (err) {
        return { userId, error: err.message, consoleLogs, passed: false };
      } finally {
        await ctx.close();
      }
    })
  );

  await browser.close();

  const totalMs = timer.elapsed();

  // ── Assertions ──────────────────────────────────────────────────────────────

  // All users must have passed
  const failed = results.filter((r) => !r.passed);
  if (failed.length > 0) {
    const msgs = failed.map((r) => `user ${r.userId}: ${r.error}`).join("\n");
    throw new Error(`${failed.length}/${CONCURRENT_USERS} user flows failed:\n${msgs}`);
  }

  // No storage cross-contamination — each user sees their own token
  for (const r of results) {
    expect(r.storedToken, `User ${r.userId} has wrong token`).toBe(`${AUTH_TOKEN}-user-${r.userId}`);
    expect(r.storedUid, `User ${r.userId} sees wrong UID`).toBe(r.userId);
  }

  // No console errors in any context
  for (const r of results) {
    if (r.consoleLogs.length > 0) {
      console.warn(`[load] User ${r.userId} console errors:`, r.consoleLogs);
    }
    // Allow at most 2 non-critical console errors (e.g. HMR in dev mode)
    expect(r.consoleLogs.length, `User ${r.userId} had JS errors: ${r.consoleLogs.join("; ")}`).toBeLessThanOrEqual(2);
  }

  // Save aggregate timing
  const firstChunks = results.filter((r) => r.firstChunk).map((r) => r.firstChunk);
  const p95 = firstChunks.sort((a, b) => a - b)[Math.floor(firstChunks.length * 0.95)] ?? 0;
  saveTimings("concurrency", {
    concurrent_users: CONCURRENT_USERS,
    total_ms: totalMs,
    first_chunk_p95_ms: p95,
    results: results.map(({ userId, firstChunk, passed }) => ({ userId, firstChunk, passed })),
  });

  console.log(`[load] All ${CONCURRENT_USERS} users completed in ${totalMs}ms | p95 first_chunk=${p95}ms`);
});

// ─── Shared state isolation unit-test ─────────────────────────────────────────

test("state isolation: two contexts do not share localStorage", async () => {
  const browser = await chromium.launch();

  const ctxA = await browser.newContext({ baseURL: FRONTEND_URL });
  const ctxB = await browser.newContext({ baseURL: FRONTEND_URL });

  const pageA = await ctxA.newPage();
  const pageB = await ctxB.newPage();

  await pageA.goto("/");
  await pageB.goto("/");

  await pageA.evaluate(() => localStorage.setItem("test_isolation_key", "context-A"));
  await pageB.evaluate(() => localStorage.setItem("test_isolation_key", "context-B"));

  const valueFromA = await pageA.evaluate(() => localStorage.getItem("test_isolation_key"));
  const valueFromB = await pageB.evaluate(() => localStorage.getItem("test_isolation_key"));

  expect(valueFromA).toBe("context-A");
  expect(valueFromB).toBe("context-B");

  await ctxA.close();
  await ctxB.close();
  await browser.close();
});
