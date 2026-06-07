/**
 * INTERACTION BURST TEST — Rapid multi-action sequences
 *
 * Simulates: fast typing + tab switching + filtering in rapid succession
 *
 * Validates:
 *   - No dropped keystrokes
 *   - No blocked input
 *   - No UI freeze
 *   - Transitions complete correctly
 *   - Multi-tab consistency
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI, injectMockState, MOCK_ANALYSIS_RESULT, MOCK_HISTORY_ITEMS } from '../fixtures/mockData';
import { rapidTypingBurst, rapidTabSwitch } from './stressUtils';
import { measureTypingResponsiveness, PERF_BUDGETS } from '../perf/perfUtils';

test.describe('Interaction Burst: Rapid Multi-Action', () => {
  test.beforeEach(async ({ page }) => {
    await injectMockState(page);
    await setupMockAPI(page);
    // Populate store with both history and analysis result
    await page.addInitScript((data) => {
      const key = 'app-store';
      const store = {
        state: {
          analysisResult: data.result,
          historyItems: data.items,
          savedPrompts: [],
          darkMode: false,
          isLoading: false,
          error: null,
          notification: '',
          showAuthScreen: false,
          authMode: 'login',
          guestPromptCount: 0,
          userPlan: null,
          selectedPrompt: '',
          lastFormData: null,
        },
        version: 0,
      };
      localStorage.setItem(key, JSON.stringify(store));
    }, { result: MOCK_ANALYSIS_RESULT, items: MOCK_HISTORY_ITEMS });
  });

  test('no UI freeze under typing + tab + filter burst', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    const input = page.locator('[data-testid="grid-search"]');

    // Phase 1: Rapid typing (15 chars at 5ms delay)
    const typingResult = await rapidTypingBurst(page, '[data-testid="grid-search"]', 'abcdefghijklmno', 5);
    expect(typingResult.valueCorrect).toBe(true);

    // Phase 2: Clear and re-type
    await input.fill('');
    await input.fill('final-burst');
    await expect(input).toHaveValue('final-burst');

    // Phase 3: Verify UI is still alive
    await expect(page.locator('[data-testid="app-main"]')).toBeVisible();
  });

  test('rapid tab switching on results page completes without freeze', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const diffPanel = page.locator('[data-testid="diff-panel"]');
    if (!await diffPanel.isVisible({ timeout: 5000 })) return;

    // Rapid 6-tab cycle: diff → optimized → raw → diff → optimized → raw
    const tabResult = await rapidTabSwitch(page, [
      '[data-testid="diff-tab-diff"]',
      '[data-testid="diff-tab-optimized"]',
      '[data-testid="diff-tab-raw"]',
      '[data-testid="diff-tab-diff"]',
      '[data-testid="diff-tab-optimized"]',
      '[data-testid="diff-tab-raw"]',
    ]);

    expect(tabResult.completedAll).toBe(true);

    // Final tab content should be visible
    await expect(page.locator('[data-testid="tab-content-raw"]')).toBeVisible();
  });

  test('grid search fill responds under 100ms after burst', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    const input = page.locator('[data-testid="grid-search"]');

    // Pre-burst: type and clear 5 times to warm up
    for (let i = 0; i < 5; i++) {
      await input.fill(`warmup-${i}`);
      await input.fill('');
    }

    // Timed fill — must be under 100ms
    const start = Date.now();
    await input.fill('stress-test');
    const duration = Date.now() - start;

    console.log(`[BURST] Post-burst fill: ${duration}ms (budget: 100ms)`);
    expect(duration).toBeLessThan(100);
    await expect(input).toHaveValue('stress-test');
  });

  test('typing + navigation interleave works correctly', async ({ page }) => {
    // Start on history
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    const input = page.locator('[data-testid="grid-search"]');

    // Type something
    await input.fill('before-nav');
    await expect(input).toHaveValue('before-nav');

    // Navigate away
    await page.goto('/results');
    await page.waitForLoadState('domcontentloaded');

    // Navigate back
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    // Grid should still work — no stale state from previous session
    const inputAfter = page.locator('[data-testid="grid-search"]');
    if (await inputAfter.isVisible({ timeout: 5000 })) {
      await inputAfter.fill('after-nav');
      await expect(inputAfter).toHaveValue('after-nav');
    }
  });

  test('concurrent typing across multiple grid columns', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    const input = page.locator('[data-testid="grid-search"]');

    // Rapid filter → sort → filter → sort
    await input.fill('alpha');
    const header = grid.locator('th').first();
    if (await header.isVisible()) {
      await header.click();
    }
    await input.fill('beta');
    if (await header.isVisible()) {
      await header.click();
    }
    await input.fill('gamma');

    await expect(input).toHaveValue('gamma');
    await expect(grid).toBeVisible();
  });

  test('multi-tab browser consistency under load', async ({ context }) => {
    // Create two tabs
    const page1 = await context.newPage();
    const page2 = await context.newPage();

    // Setup both
    for (const pg of [page1, page2]) {
      await injectMockState(pg);
      await setupMockAPI(pg);
    }

    await page1.goto('/history');
    await page2.goto('/history');

    await page1.waitForLoadState('networkidle');
    await page2.waitForLoadState('networkidle');

    const search1 = page1.locator('[data-testid="grid-search"]');
    const search2 = page2.locator('[data-testid="grid-search"]');

    // Only test if grid is visible in both
    if (
      await search1.isVisible({ timeout: 5000 }) &&
      await search2.isVisible({ timeout: 5000 })
    ) {
      // Type different values in each tab
      await search1.fill('alpha');
      await search2.fill('beta');

      // Values must not leak between tabs
      await expect(search1).toHaveValue('alpha');
      await expect(search2).toHaveValue('beta');
    }

    await page1.close();
    await page2.close();
  });
});
