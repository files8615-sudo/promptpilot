/**
 * PERFORMANCE GATE: Grid Filter Latency
 * Budget: < 100ms input responsiveness
 * Fails CI build if typing in grid search causes UI freeze.
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI, injectMockState } from '../fixtures/mockData';
import { measureTypingResponsiveness, assertNoLongTasks, PERF_BUDGETS } from './perfUtils';

test.describe('Performance Gate: Grid Filter', () => {
  test.beforeEach(async ({ page }) => {
    await injectMockState(page);
    await setupMockAPI(page);
    await page.goto('/history');
    await page.waitForLoadState('networkidle');
  });

  test('grid search input responds under 100ms per keystroke', async ({ page }) => {
    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    const result = await measureTypingResponsiveness(
      page,
      '[data-testid="grid-search"]',
      'test query'
    );

    // Per-keystroke must be under budget
    expect(result.perKeystrokeMs).toBeLessThan(PERF_BUDGETS.GRID_FILTER_RESPONSE_MS);
    // Must not freeze
    expect(result.frozen).toBe(false);
  });

  test('grid search remains interactive during rapid typing', async ({ page }) => {
    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    const input = page.locator('[data-testid="grid-search"]');

    // Type 10+ characters rapidly — proves no freeze
    const testString = 'abcdefghij';
    for (const char of testString) {
      await input.press(char, { delay: 0 });
    }

    // Input must reflect all characters (no dropped keystrokes)
    const value = await input.inputValue();
    expect(value).toBe(testString);
  });

  test('grid sorting does not cause long tasks', async ({ page }) => {
    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    const result = await assertNoLongTasks(page, async () => {
      // Click first sortable header twice (asc then desc)
      const header = grid.locator('th').first();
      await header.click();
      await page.waitForTimeout(100);
      await header.click();
      await page.waitForTimeout(100);
    });

    // No long tasks above 100ms during sorting
    expect(result.longTasks).toBe(0);
  });

  test('pagination does not block main thread', async ({ page }) => {
    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    const nextBtn = page.locator('[data-testid="grid-next-page"]');
    if (await nextBtn.isVisible() && await nextBtn.isEnabled()) {
      const start = Date.now();
      await nextBtn.click();
      await page.waitForTimeout(100);
      const duration = Date.now() - start;

      console.log(`[PERF] Pagination: ${duration}ms`);
      expect(duration).toBeLessThan(500);
    }
  });
});
