/**
 * Stress test utilities — session duration and interaction burst measurement.
 * Tracks timing deltas and memory across iterations to detect degradation.
 */
import { type Page, expect } from '@playwright/test';

// ── Session Metrics ───────────────────────────────────────────────────────────

export interface IterationMetric {
  iteration: number;
  durationMs: number;
  jsHeapMB: number | null;
}

export interface SessionReport {
  iterations: IterationMetric[];
  avgDurationMs: number;
  maxDurationMs: number;
  minDurationMs: number;
  degradationPct: number;  // % slower last 5 vs first 5
  memoryLeakMB: number;    // heap growth from first to last
  passed: boolean;
}

/**
 * Measures JS heap size in MB. Returns null if not available.
 */
export async function getHeapSizeMB(page: Page): Promise<number | null> {
  try {
    const heap = await page.evaluate(() => {
      const perf = (performance as any);
      if (perf.memory) {
        return perf.memory.usedJSHeapSize / (1024 * 1024);
      }
      return null;
    });
    return heap;
  } catch {
    return null;
  }
}

/**
 * Builds a session degradation report from an array of iteration metrics.
 * Compares first N vs last N iteration durations and memory growth.
 */
export function buildSessionReport(
  metrics: IterationMetric[],
  sampleSize: number = 5
): SessionReport {
  const durations = metrics.map((m) => m.durationMs);
  const avgDurationMs = durations.reduce((a, b) => a + b, 0) / durations.length;
  const maxDurationMs = Math.max(...durations);
  const minDurationMs = Math.min(...durations);

  // Compare first N vs last N
  const firstN = durations.slice(0, sampleSize);
  const lastN = durations.slice(-sampleSize);
  const avgFirst = firstN.reduce((a, b) => a + b, 0) / firstN.length;
  const avgLast = lastN.reduce((a, b) => a + b, 0) / lastN.length;
  const degradationPct = avgFirst > 0 ? ((avgLast - avgFirst) / avgFirst) * 100 : 0;

  // Memory growth
  const heaps = metrics.map((m) => m.jsHeapMB).filter((h): h is number => h !== null);
  const memoryLeakMB = heaps.length >= 2 ? heaps[heaps.length - 1] - heaps[0] : 0;

  // Pass criteria: <25% degradation and <50MB memory growth
  const passed = degradationPct < 25 && memoryLeakMB < 50;

  const report: SessionReport = {
    iterations: metrics,
    avgDurationMs: Math.round(avgDurationMs),
    maxDurationMs,
    minDurationMs,
    degradationPct: Math.round(degradationPct * 10) / 10,
    memoryLeakMB: Math.round(memoryLeakMB * 10) / 10,
    passed,
  };

  console.log(`[STRESS] Session Report:`);
  console.log(`  Iterations: ${metrics.length}`);
  console.log(`  Avg: ${report.avgDurationMs}ms | Max: ${maxDurationMs}ms | Min: ${minDurationMs}ms`);
  console.log(`  Degradation: ${report.degradationPct}% (first ${sampleSize} vs last ${sampleSize})`);
  console.log(`  Memory growth: ${report.memoryLeakMB}MB`);
  console.log(`  ${report.passed ? '✅ PASS' : '❌ FAIL'}`);

  return report;
}

// ── Interaction Burst Utilities ───────────────────────────────────────────────

export interface BurstResult {
  totalMs: number;
  inputValueCorrect: boolean;
  uiFrozen: boolean;
  mainContentVisible: boolean;
}

/**
 * Performs a rapid typing burst and validates no keystrokes were dropped.
 */
export async function rapidTypingBurst(
  page: Page,
  selector: string,
  text: string,
  delayMs: number = 5
): Promise<{ totalMs: number; valueCorrect: boolean }> {
  const input = page.locator(selector);
  await expect(input).toBeVisible();

  const start = Date.now();
  await input.fill(''); // Clear first
  await input.type(text, { delay: delayMs });
  const totalMs = Date.now() - start;

  const actualValue = await input.inputValue();
  const valueCorrect = actualValue === text;

  console.log(
    `[BURST] Typing "${text}" (${text.length} chars): ${totalMs}ms | Value correct: ${valueCorrect}`
  );

  return { totalMs, valueCorrect };
}

/**
 * Performs rapid tab switching and validates final tab is correct.
 */
export async function rapidTabSwitch(
  page: Page,
  tabSelectors: string[]
): Promise<{ totalMs: number; completedAll: boolean }> {
  const start = Date.now();
  let completedAll = true;

  for (const selector of tabSelectors) {
    const tab = page.locator(selector);
    if (await tab.isVisible({ timeout: 1000 })) {
      await tab.click();
    } else {
      completedAll = false;
    }
  }

  const totalMs = Date.now() - start;

  console.log(
    `[BURST] Tab switching (${tabSelectors.length} tabs): ${totalMs}ms | All completed: ${completedAll}`
  );

  return { totalMs, completedAll };
}
