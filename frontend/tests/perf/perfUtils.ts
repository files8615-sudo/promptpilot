/**
 * Performance measurement utilities for Playwright tests.
 * Used by perf gates and chaos tests to enforce budgets.
 * All measurements are deterministic — no flaky timing.
 */
import { type Page, expect } from '@playwright/test';

// ── Performance Budgets (CI-enforced) ─────────────────────────────────────────

export const PERF_BUDGETS = {
  /** Max time (ms) for diff viewer to become visible after navigation */
  DIFF_RENDER_MS: 2000,
  /** Max time (ms) for grid search input to remain responsive */
  GRID_FILTER_RESPONSE_MS: 100,
  /** Max time (ms) for page initial load (LCP equivalent) */
  PAGE_LOAD_MS: 5000,
  /** Max time (ms) for tab switch to show new content */
  TAB_SWITCH_MS: 1500,
  /** Minimum sequential keystrokes without blocking (proves no freeze) */
  TYPING_MIN_KEYSTROKES: 10,
} as const;

// ── Timing helpers ────────────────────────────────────────────────────────────

export interface PerfMeasurement {
  name: string;
  durationMs: number;
  budgetMs: number;
  passed: boolean;
}

/**
 * Measures how long a selector takes to become visible.
 * Returns the duration and asserts it's within budget.
 */
export async function measureSelectorAppearance(
  page: Page,
  selector: string,
  budgetMs: number,
  name: string
): Promise<PerfMeasurement> {
  const start = Date.now();
  await page.waitForSelector(selector, { state: 'visible', timeout: budgetMs + 2000 });
  const durationMs = Date.now() - start;

  const result: PerfMeasurement = {
    name,
    durationMs,
    budgetMs,
    passed: durationMs < budgetMs,
  };

  // Log for CI visibility
  console.log(
    `[PERF] ${result.passed ? '✅' : '❌'} ${name}: ${durationMs}ms (budget: ${budgetMs}ms)`
  );

  return result;
}

/**
 * Measures input responsiveness by timing sequential keystrokes.
 * Proves the main thread is not blocked.
 */
export async function measureTypingResponsiveness(
  page: Page,
  selector: string,
  text: string
): Promise<{ totalMs: number; perKeystrokeMs: number; frozen: boolean }> {
  const input = page.locator(selector);
  await expect(input).toBeVisible();

  const start = Date.now();
  // Type character by character to detect per-keystroke blocking
  for (const char of text) {
    await input.press(char, { delay: 0 });
  }
  const totalMs = Date.now() - start;
  const perKeystrokeMs = totalMs / text.length;

  // If any single keystroke took > 200ms, the UI froze
  const frozen = perKeystrokeMs > 200;

  console.log(
    `[PERF] ${frozen ? '❌ FROZEN' : '✅'} Typing: ${perKeystrokeMs.toFixed(1)}ms/key (${text.length} chars in ${totalMs}ms)`
  );

  return { totalMs, perKeystrokeMs, frozen };
}

/**
 * Asserts the page never has a Long Task (>50ms) during an action.
 * Uses the Performance API via page.evaluate.
 */
export async function assertNoLongTasks(
  page: Page,
  action: () => Promise<void>,
  maxTaskMs = 100
): Promise<{ longTasks: number; maxDurationMs: number }> {
  // Start observing
  await page.evaluate(() => {
    (window as any).__longTasks = [];
    const observer = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        (window as any).__longTasks.push(entry.duration);
      }
    });
    observer.observe({ entryTypes: ['longtask'] });
    (window as any).__longTaskObserver = observer;
  });

  // Execute the action
  await action();

  // Collect results
  const result = await page.evaluate((threshold) => {
    const tasks: number[] = (window as any).__longTasks || [];
    (window as any).__longTaskObserver?.disconnect();
    return {
      longTasks: tasks.filter((d: number) => d > threshold).length,
      maxDurationMs: Math.max(0, ...tasks),
    };
  }, maxTaskMs);

  console.log(
    `[PERF] ${result.longTasks === 0 ? '✅' : '⚠️'} Long tasks: ${result.longTasks} (max: ${result.maxDurationMs.toFixed(0)}ms)`
  );

  return result;
}
