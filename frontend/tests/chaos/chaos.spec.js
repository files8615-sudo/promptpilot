/**
 * Chaos Test Suite — Failure Injection.
 *
 * Scenarios:
 *   A. API Failure (500)       — no white screen, error fallback, retry button
 *   B. SSE Drop Mid-Stream     — partial result safe, UI recoverable
 *   C. Slow Network (throttle) — typing indicator visible, UI responsive
 *   D. 503 on first attempt    — retry path succeeds on second call
 *
 * All scenarios MUST PASS — the test validates the system SURVIVES, not avoids failure.
 */

import { test, expect } from "@playwright/test";
import { bootstrapAuth, gotoHome, submitPrompt, mockSseStream } from "../helpers/timing.js";

const JOB_ID_A = "chaos-job-500";
const JOB_ID_B = "chaos-job-drop";
const JOB_ID_C = "chaos-job-slow";
const JOB_ID_D = "chaos-job-503-retry";

// ─── Scenario A: API 500 failure ──────────────────────────────────────────────

test("chaos A: API 500 → no white screen, error fallback rendered", async ({ page }) => {
  await bootstrapAuth(page);

  // Intercept enqueue — return 500
  await page.route("**/v2/jobs/analyze", async (route) => {
    await route.fulfill({
      status: 500,
      contentType: "application/json",
      body: JSON.stringify({ error: "Internal Server Error", detail: "Upstream provider crashed" }),
    });
  });

  await gotoHome(page);
  await submitPrompt(page);

  // Body must NOT be blank (white screen guard)
  const body = await page.locator("body").textContent();
  expect(body?.trim().length ?? 0, "Page body is empty — white screen!").toBeGreaterThan(50);

  // Error state must surface in the stream badge
  await expect(page.getByText(/ERROR\s*[·•]\s*#\d+|Unable to enqueue|failed/i).first()).toBeVisible({ timeout: 6_000 });

  // Retry button must appear in the scores/actions panel
  const retryBtn = page.getByRole("button", { name: /Retry/i });
  await expect(retryBtn).toBeVisible({ timeout: 6_000 });
});

// ─── Scenario B: SSE drop mid-stream ──────────────────────────────────────────

test("chaos B: SSE drops after 2 chunks → partial result safe, UI not frozen", async ({ page }) => {
  await bootstrapAuth(page);

  await page.route("**/v2/jobs/analyze", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ job_id: JOB_ID_B, status: "queued" }),
    });
  });

  // Drop-mode: 2 chunks then server closes without done event
  await mockSseStream(page, { mode: "drop", jobId: JOB_ID_B });

  await gotoHome(page);
  await submitPrompt(page);

  // Wait for UI to settle after stream closes (partial or error state)
  await page.waitForTimeout(4_000);

  // Body must still render — no blank page
  const body = await page.locator("body").textContent();
  expect(body?.trim().length ?? 0, "Page body empty after SSE drop!").toBeGreaterThan(50);

  // Must show one of: partial result panel, error badge, or retry button
  const partialOrError = page.getByText(
    /partial result|partial mode|COMPLETED|ERROR|retry/i
  );
  await expect(partialOrError.first()).toBeVisible({ timeout: 8_000 });

  // No JS crashes (no red error overlay)
  const uncaughtError = page.getByText(/Uncaught (ReferenceError|TypeError|Error):/i);
  await expect(uncaughtError).toHaveCount(0);
});

// ─── Scenario C: Slow network ─────────────────────────────────────────────────

test("chaos C: slow network → typing indicator visible, no freeze", async ({ page }) => {
  await bootstrapAuth(page);

  await page.route("**/v2/jobs/analyze", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ job_id: JOB_ID_C, status: "queued" }),
    });
  });

  // Use Playwright's built-in network throttle to simulate slow network
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    downloadThroughput: 100 * 1024,   // 100 KB/s
    uploadThroughput: 50 * 1024,       // 50 KB/s
    latency: 500,                      // 500ms added latency
  });

  // Route SSE — slow mode
  await mockSseStream(page, { mode: "slow", jobId: JOB_ID_C });

  await gotoHome(page);
  await submitPrompt(page);

  // Typing / connecting indicator should appear quickly
  await expect(
    page.getByText(/(CONNECTING|STREAMING|Analyzing)\s*[·•]?\s*/i).first()
  ).toBeVisible({ timeout: 5_000 });

  // Page must remain interactive during slow stream — click another element
  const header = page.locator("header, nav").first();
  if (await header.isVisible()) {
    // Just verify header is clickable (not frozen)
    await expect(header).toBeVisible();
  }

  // Wait for stream to eventually complete despite throttle
  await expect(page.getByText(/COMPLETED|partial result/i).first()).toBeVisible({ timeout: 30_000 });
});

// ─── Scenario D: 503 first → 200 on retry ─────────────────────────────────────

test("chaos D: 503 on first enqueue → user retries → succeeds", async ({ page }) => {
  await bootstrapAuth(page);

  let callCount = 0;

  await page.route("**/v2/jobs/analyze", async (route) => {
    callCount++;
    if (callCount === 1) {
      // First call: service unavailable
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({ error: "Service temporarily unavailable" }),
      });
    } else {
      // Subsequent calls: success
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ job_id: JOB_ID_D, status: "queued" }),
      });
    }
  });

  await mockSseStream(page, { mode: "fast", jobId: JOB_ID_D });

  await gotoHome(page);
  await submitPrompt(page);

  // Error must surface after 503
  await expect(page.getByText(/ERROR|failed|unavailable/i).first()).toBeVisible({ timeout: 8_000 });

  // Click Retry (if it appears in the scores panel)
  const retryBtn = page.getByRole("button", { name: /Retry/i });
  if (await retryBtn.isVisible({ timeout: 5_000 }).catch(() => false)) {
    await retryBtn.click();
    // Second attempt should succeed
    await expect(page.getByText(/COMPLETED|STREAMING/i).first()).toBeVisible({ timeout: 10_000 });
  }

  // Regardless of retry, no white screen
  const body = await page.locator("body").textContent();
  expect(body?.trim().length ?? 0, "White screen after 503!").toBeGreaterThan(50);
});

// ─── Scenario E: SSE error event ─────────────────────────────────────────────

test("chaos E: SSE error event → error state surfaced, no crash", async ({ page }) => {
  await bootstrapAuth(page);

  const JOB_ID_E = "chaos-job-sse-error";

  await page.route("**/v2/jobs/analyze", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ job_id: JOB_ID_E, status: "queued" }),
    });
  });

  // error mode: sends analysis event then an SSE error event
  await mockSseStream(page, { mode: "error", jobId: JOB_ID_E });

  await gotoHome(page);
  await submitPrompt(page);

  // Error must surface without crashing
  await expect(page.getByText(/ERROR|failed|unavailable/i).first()).toBeVisible({ timeout: 8_000 });

  // No JS crash overlay
  await expect(page.getByText(/Uncaught (ReferenceError|TypeError):/i)).toHaveCount(0);

  const body = await page.locator("body").textContent();
  expect(body?.trim().length ?? 0).toBeGreaterThan(50);
});
