/**
 * Performance Gate — user-perceived latency enforcement.
 *
 * Thresholds (BUILD-FAILING):
 *   first_stream_chunk_ms  < 1 000 ms
 *   roi_visible_ms         < 2 500 ms
 *   full_stream_ms         < 5 000 ms
 *
 * Uses the live mock backend (TEST_MODE=true). Each test is fully isolated.
 */

import { test, expect } from "@playwright/test";
import { bootstrapAuth, makeTimer, gotoHome, submitPrompt, saveTimings, mockAnalyzeEndpoint, mockSseStream } from "../helpers/timing.js";

const JOB_ID = "perf-test-job";
const PROMPT = "Write a professional enterprise email summarising Q3 performance metrics";

// ─── Setup shared for every perf test ────────────────────────────────────────
test.beforeEach(async ({ page }) => {
  await bootstrapAuth(page);

  // Route the enqueue endpoint — always returns JOB_ID so SSE route matches
  await mockAnalyzeEndpoint(page, { jobId: JOB_ID });

  // Route SSE endpoint — fast mode: instant analysis + 5 chunks + done
  await mockSseStream(page, { mode: "fast", jobId: JOB_ID });

  await gotoHome(page);
});

// ─── 1. First chunk arrival ───────────────────────────────────────────────────

test("performance gate: first stream chunk < 1 000 ms", async ({ page }) => {
  const timer = makeTimer();

  // Navigate + submit
  timer.mark();
  await submitPrompt(page, PROMPT);

  // First visible streaming state token means at least the analysis event landed
  await expect(page.getByText(/(CONNECTING|STREAMING)\s*[·•]\s*#\d+/i)).toBeVisible({ timeout: 3_000 });
  const firstChunkMs = timer.elapsed();

  console.log(`[perf] first_stream_chunk_ms = ${firstChunkMs}`);

  saveTimings("first_chunk", { first_stream_chunk_ms: firstChunkMs });
  expect(firstChunkMs, `First chunk took ${firstChunkMs}ms — threshold: 1000ms`).toBeLessThan(1_000);
});

// ─── 2. ROI visibility (currently: prompt panel visible) ─────────────────────

test("performance gate: streaming panel visible < 2 500 ms", async ({ page }) => {
  const timer = makeTimer();
  timer.mark();

  await submitPrompt(page, PROMPT);

  const promptPanel = page.locator("section").filter({ hasText: /Live optimized prompt/i }).first();
  await expect(promptPanel).toBeVisible({ timeout: 4_000 });
  const roiMs = timer.elapsed();

  console.log(`[perf] roi_visible_ms = ${roiMs}`);

  saveTimings("roi_visible", { roi_visible_ms: roiMs });
  expect(roiMs, `Streaming panel took ${roiMs}ms — threshold: 2500ms`).toBeLessThan(2_500);
});

// ─── 3. Full stream completion ────────────────────────────────────────────────

test("performance gate: full stream completes < 5 000 ms", async ({ page }) => {
  const timer = makeTimer();
  timer.mark();

  await submitPrompt(page, PROMPT);

  // Wait for COMPLETED badge — marks terminal stream state
  await expect(page.getByText(/COMPLETED\s*[·•]\s*#\d+/i)).toBeVisible({ timeout: 7_000 });
  const fullStreamMs = timer.elapsed();

  console.log(`[perf] full_stream_ms = ${fullStreamMs}`);

  saveTimings("full_stream", { full_stream_ms: fullStreamMs });
  expect(fullStreamMs, `Stream took ${fullStreamMs}ms end-to-end — threshold: 5000ms`).toBeLessThan(5_000);
});

// ─── 4. Aggregate timing report (all three in one pass) ──────────────────────

test("performance gate: aggregate timing report", async ({ page }) => {
  const timings = {};
  const timer = makeTimer();

  // ── Submit ──────────────────────────────────────────────────────────────────
  timer.mark();
  await submitPrompt(page, PROMPT);

  // ── First chunk ─────────────────────────────────────────────────────────────
  await expect(page.getByText(/(CONNECTING|STREAMING)\s*[·•]\s*#\d+/i)).toBeVisible({ timeout: 3_000 });
  timings.first_stream_chunk_ms = timer.elapsed();

  // ── Panel visible ───────────────────────────────────────────────────────────
  const promptPanel = page.locator("section").filter({ hasText: /Live optimized prompt/i }).first();
  await expect(promptPanel).toBeVisible({ timeout: 4_000 });
  timings.roi_visible_ms = timer.elapsed();

  // ── Completion ──────────────────────────────────────────────────────────────
  await expect(page.getByText(/COMPLETED\s*[·•]\s*#\d+/i)).toBeVisible({ timeout: 7_000 });
  timings.full_stream_ms = timer.elapsed();

  console.log(`[perf] aggregate:`, timings);
  saveTimings("aggregate", timings);

  // Enforce all thresholds
  expect(timings.first_stream_chunk_ms, `first_chunk: ${timings.first_stream_chunk_ms}ms`).toBeLessThan(1_000);
  expect(timings.roi_visible_ms,        `roi_visible: ${timings.roi_visible_ms}ms`        ).toBeLessThan(2_500);
  expect(timings.full_stream_ms,        `full_stream: ${timings.full_stream_ms}ms`        ).toBeLessThan(5_000);
});
