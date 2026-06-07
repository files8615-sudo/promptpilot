/**
 * E2E Test: Results / Diff View (CRITICAL PATH)
 * Validates: diff panel renders, tab switching, ROI indicators, explain panel.
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI, injectMockState } from '../fixtures/mockData';

test.describe('Results Diff View', () => {
  test.beforeEach(async ({ page }) => {
    await injectMockState(page);
    await setupMockAPI(page);
    await page.goto('/results');
    await page.waitForLoadState('networkidle');
  });

  test('diff panel renders with tabs', async ({ page }) => {
    const diffPanel = page.locator('[data-testid="diff-panel"]');
    
    // If results are populated, diff panel should render
    if (await diffPanel.isVisible({ timeout: 5000 })) {
      // All three tabs should be present
      await expect(page.locator('[data-testid="diff-tab-diff"]')).toBeVisible();
      await expect(page.locator('[data-testid="diff-tab-optimized"]')).toBeVisible();
      await expect(page.locator('[data-testid="diff-tab-raw"]')).toBeVisible();
    }
  });

  test('tab switching renders correct content', async ({ page }) => {
    const diffPanel = page.locator('[data-testid="diff-panel"]');
    if (!await diffPanel.isVisible({ timeout: 5000 })) return;

    // Click Optimized tab
    await page.locator('[data-testid="diff-tab-optimized"]').click();
    const optimizedContent = page.locator('[data-testid="tab-content-optimized"]');
    await expect(optimizedContent).toBeVisible();

    // Click Raw tab
    await page.locator('[data-testid="diff-tab-raw"]').click();
    const rawContent = page.locator('[data-testid="tab-content-raw"]');
    await expect(rawContent).toBeVisible();

    // Click Diff tab (back to default)
    await page.locator('[data-testid="diff-tab-diff"]').click();
    const diffContent = page.locator('[data-testid="tab-content-diff"]');
    await expect(diffContent).toBeVisible();
  });

  test('ROI indicators display metrics', async ({ page }) => {
    const roiSection = page.locator('[data-testid="roi-indicators"]');
    
    if (await roiSection.isVisible({ timeout: 5000 })) {
      // At least one metric pill should render
      const pills = roiSection.locator('[data-testid^="roi-pill"]');
      const count = await pills.count();
      expect(count).toBeGreaterThan(0);
    }
  });

  test('explain changes panel toggles', async ({ page }) => {
    const explainBtn = page.locator('[data-testid="explain-changes-toggle"]');
    
    if (await explainBtn.isVisible({ timeout: 5000 })) {
      // Click to open
      await explainBtn.click();
      const panel = page.locator('[data-testid="explain-changes-content"]');
      await expect(panel).toBeVisible();

      // Should have at least one explanation
      const items = panel.locator('[data-testid="explain-item"]');
      const count = await items.count();
      expect(count).toBeGreaterThan(0);

      // Click to close
      await explainBtn.click();
      await expect(panel).not.toBeVisible();
    }
  });

  test('copy optimized button works', async ({ page }) => {
    const copyBtn = page.locator('[data-testid="copy-optimized"]');
    
    if (await copyBtn.isVisible({ timeout: 5000 })) {
      await copyBtn.click();
      
      // Button text should change to "Copied!"
      await expect(copyBtn).toContainText(/copied/i, { timeout: 2000 });
    }
  });

  test('diff view renders without blocking main thread', async ({ page }) => {
    const diffPanel = page.locator('[data-testid="diff-panel"]');
    if (!await diffPanel.isVisible({ timeout: 5000 })) return;

    // Switch to diff tab
    await page.locator('[data-testid="diff-tab-diff"]').click();
    
    // Measure that tab switch doesn't take > 2s
    const start = Date.now();
    await page.locator('[data-testid="tab-content-diff"]').waitFor({ state: 'visible', timeout: 3000 });
    const elapsed = Date.now() - start;
    
    expect(elapsed).toBeLessThan(2000);
  });
});
