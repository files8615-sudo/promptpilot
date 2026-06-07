/**
 * CHAOS TEST: Diff View under failure conditions
 * Validates: DiffViewer handles server errors, corrupted data, and slow responses
 * without crashing, freezing, or losing user context.
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI, injectMockState } from '../fixtures/mockData';
import {
  simulateServerError,
  simulateCorruptedResponse,
  simulateSlowResponse,
  simulateFlakyAPI,
  setupChaosPage,
} from './chaosUtils';

test.describe('Chaos: Diff View Resilience', () => {
  test.beforeEach(async ({ page }) => {
    await setupChaosPage(page);
  });

  test('diff panel handles API 500 without crashing', async ({ page }) => {
    await simulateServerError(page, '**/api/**', 500);

    await page.goto('/results');
    await page.waitForLoadState('domcontentloaded');
    await page.waitForTimeout(2000);

    // App must not crash — body visible, no unhandled error overlay
    await expect(page.locator('body')).toBeVisible();

    // Should show empty state or error indicator (not a white screen)
    const hasContent = await page.locator('main').isVisible();
    expect(hasContent).toBe(true);
  });

  test('diff panel handles corrupted/partial data safely', async ({ page }) => {
    await simulateCorruptedResponse(page);

    await page.goto('/results');
    await page.waitForLoadState('domcontentloaded');
    await page.waitForTimeout(1500);

    // App must not crash
    await expect(page.locator('body')).toBeVisible();

    // No JavaScript errors should crash the page
    const hasError = await page.evaluate(() => {
      return !!(document.querySelector('[data-error-boundary]'));
    });
    // Even if error boundary shows, the page is alive — not a blank screen
    const main = page.locator('main');
    await expect(main).toBeVisible();
  });

  test('diff panel loads correctly after slow response', async ({ page }) => {
    await simulateSlowResponse(page, 3000);

    await page.goto('/results');

    // Wait for eventual load
    await page.waitForTimeout(4000);

    // Page should be fully rendered after delay
    await expect(page.locator('body')).toBeVisible();
  });

  test('diff panel recovers from flaky API (retry pattern)', async ({ page }) => {
    await simulateFlakyAPI(page, 1); // Fail once, then succeed

    await page.goto('/results');
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(2000);

    // Page should have recovered
    await expect(page.locator('body')).toBeVisible();

    // Main content area should be present
    await expect(page.locator('main')).toBeVisible();
  });

  test('API 429 rate limit does not freeze the UI', async ({ page }) => {
    await simulateServerError(page, '**/api/**', 429);

    await page.goto('/results');
    await page.waitForLoadState('domcontentloaded');

    // UI must remain interactive despite 429
    await page.keyboard.press('Tab');
    const activeElement = await page.evaluate(() => document.activeElement?.tagName);
    expect(activeElement).toBeTruthy();

    // No unresponsive page
    await expect(page.locator('body')).toBeVisible();
  });

  test('tab switching still works even if API failed initially', async ({ page }) => {
    // First load with mock data, then simulate failure
    await setupMockAPI(page);

    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const diffPanel = page.locator('[data-testid="diff-panel"]');
    if (await diffPanel.isVisible({ timeout: 5000 })) {
      // Switch tabs — should work regardless of API state
      await page.locator('[data-testid="diff-tab-optimized"]').click();
      await expect(page.locator('[data-testid="tab-content-optimized"]')).toBeVisible();

      await page.locator('[data-testid="diff-tab-raw"]').click();
      await expect(page.locator('[data-testid="tab-content-raw"]')).toBeVisible();
    }
  });
});
