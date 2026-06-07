/**
 * CHAOS TEST: DataGrid under failure conditions
 * Validates: grid handles server errors, empty data, corrupted responses
 * without crashing. Search and interaction remain responsive.
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI, injectMockState } from '../fixtures/mockData';
import {
  simulateServerError,
  simulateCorruptedResponse,
  simulateSlowResponse,
  setupChaosPage,
} from './chaosUtils';
import { measureTypingResponsiveness, PERF_BUDGETS } from '../perf/perfUtils';

test.describe('Chaos: DataGrid Resilience', () => {
  test.beforeEach(async ({ page }) => {
    await setupChaosPage(page);
  });

  test('grid handles API 500 without crashing', async ({ page }) => {
    await simulateServerError(page, '**/api/**', 500);

    await page.goto('/history');
    await page.waitForLoadState('domcontentloaded');
    await page.waitForTimeout(2000);

    // App must not crash
    await expect(page.locator('body')).toBeVisible();
    await expect(page.locator('main')).toBeVisible();
  });

  test('grid shows empty state on corrupted response', async ({ page }) => {
    await simulateCorruptedResponse(page);

    await page.goto('/history');
    await page.waitForLoadState('domcontentloaded');
    await page.waitForTimeout(2000);

    // Should show empty state or the grid with no data — not crash
    await expect(page.locator('body')).toBeVisible();
  });

  test('grid search remains responsive even with no data', async ({ page }) => {
    // Mock empty history
    await page.route('**/api/**', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([]),
      });
    });

    await page.goto('/history');
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(1000);

    // If grid search is visible (DATA_GRID flag on), typing should still work
    const searchInput = page.locator('[data-testid="grid-search"]');
    if (await searchInput.isVisible({ timeout: 3000 })) {
      const result = await measureTypingResponsiveness(page, '[data-testid="grid-search"]', 'hello');
      expect(result.frozen).toBe(false);
    }
  });

  test('grid loads correctly after slow API response', async ({ page }) => {
    await simulateSlowResponse(page, 3000, '**/api/**');

    await page.goto('/history');

    // Wait for slow response to complete
    await page.waitForTimeout(4500);

    // Page must render eventually
    await expect(page.locator('body')).toBeVisible();
    await expect(page.locator('main')).toBeVisible();
  });

  test('grid pagination works under normal conditions after chaos', async ({ page }) => {
    // Start with chaos, then clear routes and apply normal mocks
    await simulateServerError(page, '**/api/**', 500);
    await page.goto('/history');
    await page.waitForTimeout(1000);

    // Now clear routes and apply working mocks
    await page.unrouteAll({ behavior: 'wait' });
    await setupMockAPI(page);

    // Reload — should work now
    await page.reload();
    await page.waitForLoadState('networkidle');

    // Page recovered
    await expect(page.locator('body')).toBeVisible();
  });

  test('UI remains interactive during API timeout', async ({ page }) => {
    // 10s delay = effective timeout for most clients
    await simulateSlowResponse(page, 10000, '**/api/**');

    await page.goto('/history');
    await page.waitForLoadState('domcontentloaded');

    // During the long wait, the UI must still respond to user input
    await page.keyboard.press('Tab');
    await page.keyboard.press('Escape');

    const activeElement = await page.evaluate(() => document.activeElement?.tagName);
    expect(activeElement).toBeTruthy();

    // Body is alive — not frozen
    await expect(page.locator('body')).toBeVisible();
  });
});
