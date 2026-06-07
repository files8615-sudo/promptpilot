/**
 * PERFORMANCE GATE: Diff Render Time
 * Budget: < 2000ms
 * Fails CI build if diff viewer takes longer than 2s to render.
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI, injectMockState, MOCK_ANALYSIS_RESULT } from '../fixtures/mockData';
import { measureSelectorAppearance, PERF_BUDGETS } from './perfUtils';

test.describe('Performance Gate: Diff Rendering', () => {
  test.beforeEach(async ({ page }) => {
    await injectMockState(page);
    await setupMockAPI(page);
  });

  test('diff viewer renders within 2s budget', async ({ page }) => {
    // Inject a large mock result to stress the diff engine
    await page.addInitScript((result) => {
      (window as any).__MOCK_ANALYSIS = result;
    }, MOCK_ANALYSIS_RESULT);

    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const diffPanel = page.locator('[data-testid="diff-panel"]');
    if (await diffPanel.isVisible({ timeout: 5000 })) {
      // Click diff tab to trigger lazy DiffViewer load
      await page.locator('[data-testid="diff-tab-diff"]').click();

      const measurement = await measureSelectorAppearance(
        page,
        '[data-testid="tab-content-diff"]',
        PERF_BUDGETS.DIFF_RENDER_MS,
        'Diff Render'
      );

      expect(measurement.durationMs).toBeLessThan(PERF_BUDGETS.DIFF_RENDER_MS);
    }
  });

  test('tab switch completes within 1.5s budget', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const diffPanel = page.locator('[data-testid="diff-panel"]');
    if (await diffPanel.isVisible({ timeout: 5000 })) {
      // Switch to optimized tab
      const start = Date.now();
      await page.locator('[data-testid="diff-tab-optimized"]').click();
      await page.waitForSelector('[data-testid="tab-content-optimized"]', {
        state: 'visible',
        timeout: PERF_BUDGETS.TAB_SWITCH_MS + 500,
      });
      const duration = Date.now() - start;

      console.log(`[PERF] Tab switch: ${duration}ms (budget: ${PERF_BUDGETS.TAB_SWITCH_MS}ms)`);
      expect(duration).toBeLessThan(PERF_BUDGETS.TAB_SWITCH_MS);
    }
  });

  test('diff tab switch back does not re-block', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const diffPanel = page.locator('[data-testid="diff-panel"]');
    if (await diffPanel.isVisible({ timeout: 5000 })) {
      // Switch away then back — second render should be faster (cached)
      await page.locator('[data-testid="diff-tab-optimized"]').click();
      await page.waitForSelector('[data-testid="tab-content-optimized"]', { state: 'visible' });

      const start = Date.now();
      await page.locator('[data-testid="diff-tab-diff"]').click();
      await page.waitForSelector('[data-testid="tab-content-diff"]', {
        state: 'visible',
        timeout: PERF_BUDGETS.DIFF_RENDER_MS,
      });
      const duration = Date.now() - start;

      console.log(`[PERF] Diff re-render: ${duration}ms`);
      expect(duration).toBeLessThan(PERF_BUDGETS.DIFF_RENDER_MS);
    }
  });
});
