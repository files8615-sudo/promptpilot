/**
 * Shared timing & SSE-control utilities for perf, chaos, and load test suites.
 */

import fs from "fs";
import path from "path";

// ─── Auth bootstrap (matches full_user_flow pattern) ─────────────────────────

/** Seed auth token into localStorage and inject auth header on enqueue calls. */
export async function bootstrapAuth(page, token = process.env.E2E_AUTH_TOKEN || "dummy") {
  await page.addInitScript((t) => {
    window.localStorage.setItem("auth_token", t);
    window.sessionStorage.setItem("auth_token", t);
    window.__TEST_AUTH_TOKEN__ = t;
  }, token);

  await page.route("**/v2/jobs/analyze", async (route) => {
    const h = { ...route.request().headers() };
    h["Authorization"] = `Bearer ${token}`;
    h["X-Loadtest-Bypass"] = "1";
    await route.continue({ headers: h });
  });
}

// ─── Timing helpers ───────────────────────────────────────────────────────────

/** Returns { mark, elapsed } — mark() records current Date.now(); elapsed() returns ms since mark. */
export function makeTimer() {
  let start = 0;
  return {
    mark: () => { start = Date.now(); },
    elapsed: () => Date.now() - start,
  };
}

/** Write timings object as JSON to tests/.results/timings/<name>.json (CI artifact target). */
export function saveTimings(name, data) {
  const dir = path.resolve("tests/.results/timings");
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, `${name}.json`);
  fs.writeFileSync(file, JSON.stringify({ ...data, _ts: new Date().toISOString() }, null, 2));
  console.log(`[timing] Saved → ${file}`);
}

// ─── Navigation helpers ───────────────────────────────────────────────────────

/** Go to "/" and wait until the prompt input is visible. */
export async function gotoHome(page) {
  await page.goto("/");
  await page.waitForSelector(
    'textarea[placeholder*="Describe the workflow request"]',
    { timeout: 20_000 }
  );

  // Dismiss cookie consent banner if present — it sits at z-[9999] and
  // will intercept pointer events for any button near the bottom of the page
  // (e.g. the "Retry" button in chaos tests).
  const cookieBanner = page.locator("#cookie-banner");
  if (await cookieBanner.isVisible({ timeout: 1_500 }).catch(() => false)) {
    await page.locator("#cookie-reject-btn").click({ timeout: 3_000 }).catch(() => {
      // If the specific button is missing, try the accept button as fallback
      return page.locator("#cookie-accept-btn, #cookie-banner button").first().click({ timeout: 2_000 }).catch(() => {});
    });
    // Wait for banner to leave the DOM so it can no longer intercept events
    await cookieBanner.waitFor({ state: "hidden", timeout: 3_000 }).catch(() => {});
  }
}

/** Fill prompt + click Generate. Returns timestamp of click. */
export async function submitPrompt(page, text = "Write a professional email template for enterprise clients") {
  const input = page.getByPlaceholder(/Describe the workflow request/i);
  await input.fill(text);
  const btn = page.getByRole("button", { name: /^Generate$/i });
  const ts = Date.now();
  await btn.click();
  return ts;
}

// ─── SSE mock helpers (use with page.route) ───────────────────────────────────

/**
 * Intercept the SSE events endpoint and replay a controlled stream.
 * @param {Page} page
 * @param {Object} opts
 * @param {"fast"|"slow"|"drop"|"error"} opts.mode
 *   fast  — instant analysis + 5 chunks + done
 *   slow  — 500 ms delay per chunk (10 chunks)
 *   drop  — 2 chunks then server closes without done event
 *   error — analysis then SSE error event
 */
export async function mockSseStream(page, { mode = "fast", jobId = "mock-job-id" } = {}) {
  const enc = (obj) => `data: ${JSON.stringify(obj)}\n\n`;
  const evt = (type, obj) => `event: ${type}\n${enc(obj)}`;

  const analysisPayload = { analysis: { task_type: "optimization", domain: "general", tone: "professional" } };

  await page.route(`**/v2/jobs/${jobId}/events`, async (route) => {
    let body = "";

    if (mode === "fast") {
      body =
        evt("analysis", analysisPayload) +
        [1, 2, 3, 4, 5].map((i) => evt("chunk", { delta: `word${i} ` })).join("") +
        evt("done", { best_prompt: "word1 word2 word3 word4 word5", analysis: analysisPayload.analysis });
    } else if (mode === "slow") {
      // We can't do real delays in route — inject slow chunks via body concatenation.
      // In CI tests, use page.waitForTimeout checks. For real delay testing use network throttle.
      body =
        evt("analysis", analysisPayload) +
        Array.from({ length: 10 }, (_, i) => evt("chunk", { delta: `slow${i} ` })).join("") +
        evt("done", { best_prompt: Array.from({ length: 10 }, (_, i) => `slow${i}`).join(" "), analysis: analysisPayload.analysis });
    } else if (mode === "drop") {
      // 2 chunks then stream ends — no done event
      body =
        evt("analysis", analysisPayload) +
        evt("chunk", { delta: "partial1 " }) +
        evt("chunk", { delta: "partial2 " });
      // intentionally no done event
    } else if (mode === "error") {
      body =
        evt("analysis", analysisPayload) +
        evt("error", { message: "Upstream provider unavailable (503)", status: "failed" });
    }

    await route.fulfill({
      status: 200,
      headers: {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        "Access-Control-Allow-Origin": "*",
      },
      body,
    });
  });
}

/**
 * Intercept /v2/jobs/analyze and return a mock job acceptance response (or error).
 */
export async function mockAnalyzeEndpoint(page, { status = 200, jobId = "mock-job-id", error = null } = {}) {
  await page.route("**/v2/jobs/analyze", async (route) => {
    if (error) {
      await route.fulfill({ status, body: JSON.stringify({ error }), contentType: "application/json" });
      return;
    }
    await route.fulfill({
      status,
      contentType: "application/json",
      body: JSON.stringify({
        job_id: jobId,
        status: "queued",
        result: null,
      }),
    });
  });
}
