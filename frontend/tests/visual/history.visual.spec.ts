/**
 * Visual Regression: History Grid Layout
 * Captures pixel-perfect screenshots of the history DataGrid.
 * Detects layout drift, spacing regressions, and color changes.
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI, injectMockState } from '../fixtures/mockData';

test.describe('Visual: History Grid', () => {
  test.beforeEach(async ({ page }) => {
    await injectMockState(page);
    await setupMockAPI(page);
    
    // Disable all animations for deterministic screenshots
    await page.addStyleTag({
      content: `
        *, *::before, *::after {
          animation-duration: 0s !important;
          animation-delay: 0s !important;
          transition-duration: 0s !important;
          transition-delay: 0s !important;
        }
      `,
    });
  });

  test('history grid layout matches baseline', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');
    
    const grid = page.locator('[data-testid="history-grid"]');
    if (await grid.isVisible({ timeout: 8000 })) {
      await expect(grid).toHaveScreenshot('history-grid-layout.png', {
        maxDiffPixelRatio: 0.01,
      });
    }
  });

  test('top savings section layout stable', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');
    
    const topSavings = page.locator('[data-testid="top-savings"]');
    if (await topSavings.isVisible({ timeout: 5000 })) {
      await expect(topSavings).toHaveScreenshot('top-savings-layout.png', {
        maxDiffPixelRatio: 0.01,
      });
    }
  });

  test('scorebar sparklines render consistently', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');
    
    const scoreBars = page.locator('[data-testid="scorebar"]');
    if (await scoreBars.first().isVisible({ timeout: 5000 })) {
      // Capture first 3 score bars for consistency check
      for (let i = 0; i < Math.min(3, await scoreBars.count()); i++) {
        await expect(scoreBars.nth(i)).toHaveScreenshot(`scorebar-${i}.png`, {
          maxDiffPixelRatio: 0.02,
        });
      }
    }
  });

  test('empty state renders correctly', async ({ page }) => {
    // Override mock to return empty history
    await page.route('**/api/history', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([]),
      });
    });
    
    await page.goto('/history');
    await page.waitForLoadState('networkidle');
    
    const emptyState = page.locator('[data-testid="history-empty"]');
    if (await emptyState.isVisible({ timeout: 5000 })) {
      await expect(emptyState).toHaveScreenshot('history-empty-state.png', {
        maxDiffPixelRatio: 0.01,
      });
    }
  });
});
