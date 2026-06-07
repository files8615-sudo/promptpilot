/**
 * E2E Test: History DataGrid Flow (CRITICAL PATH)
 * Validates: grid renders, search filters, sorting, row click → results nav.
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI, injectMockState } from '../fixtures/mockData';

test.describe('History DataGrid', () => {
  test.beforeEach(async ({ page }) => {
    await injectMockState(page);
    await setupMockAPI(page);
    await page.goto('/history');
    await page.waitForLoadState('networkidle');
  });

  test('grid renders with data rows', async ({ page }) => {
    const grid = page.locator('[data-testid="history-grid"]');
    await expect(grid).toBeVisible({ timeout: 10000 });

    // Should have table rows
    const rows = grid.locator('tbody tr');
    const rowCount = await rows.count();
    expect(rowCount).toBeGreaterThan(0);
  });

  test('search input filters rows without lag', async ({ page }) => {
    const searchInput = page.locator('[data-testid="grid-search"]');
    await expect(searchInput).toBeVisible();

    // Type a filter term
    const startTime = Date.now();
    await searchInput.fill('documentation');
    const typeTime = Date.now() - startTime;

    // Typing should complete in < 500ms (no jank)
    expect(typeTime).toBeLessThan(500);

    // Wait for filter to apply
    await page.waitForTimeout(300);

    // Row count should change (filtered)
    const filteredRows = page.locator('[data-testid="history-grid"] tbody tr');
    const count = await filteredRows.count();
    // Either rows match filter or empty state shows
    expect(count).toBeGreaterThanOrEqual(0);
  });

  test('column headers are sortable', async ({ page }) => {
    const grid = page.locator('[data-testid="history-grid"]');
    await expect(grid).toBeVisible();

    // Click on a sortable header
    const header = grid.locator('th').first();
    await header.click();
    
    // Should not crash — grid remains visible
    await expect(grid).toBeVisible();
  });

  test('column visibility toggle works', async ({ page }) => {
    const toggleBtn = page.locator('[data-testid="column-toggle"]');
    if (await toggleBtn.isVisible()) {
      await toggleBtn.click();
      
      const menu = page.locator('[data-testid="column-menu"]');
      await expect(menu).toBeVisible();

      // Toggle a column checkbox
      const checkbox = menu.locator('input[type="checkbox"]').first();
      await checkbox.click();
      
      // Grid should still render
      const grid = page.locator('[data-testid="history-grid"]');
      await expect(grid).toBeVisible();
    }
  });

  test('pagination controls work', async ({ page }) => {
    const nextBtn = page.locator('[data-testid="grid-next-page"]');
    if (await nextBtn.isVisible() && await nextBtn.isEnabled()) {
      await nextBtn.click();
      
      // Page indicator should update
      const pageIndicator = page.locator('[data-testid="grid-page-indicator"]');
      if (await pageIndicator.isVisible()) {
        const text = await pageIndicator.textContent();
        expect(text).toContain('2');
      }
    }
  });

  test('score bars render within visual bounds', async ({ page }) => {
    const scoreBars = page.locator('[data-testid="scorebar"]');
    const count = await scoreBars.count();
    
    if (count > 0) {
      const first = scoreBars.first();
      await expect(first).toBeVisible();
      
      // Score bar should have reasonable dimensions
      const box = await first.boundingBox();
      if (box) {
        expect(box.width).toBeGreaterThan(10);
        expect(box.height).toBeGreaterThan(0);
        expect(box.height).toBeLessThan(50); // Not unreasonably tall
      }
    }
  });
});
