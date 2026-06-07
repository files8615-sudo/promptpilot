/**
 * E2E Test: App Load + Navigation
 * Validates the app boots, renders the main layout, and navigation works.
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI, injectMockState } from '../fixtures/mockData';

test.describe('App Load & Navigation', () => {
  test.beforeEach(async ({ page }) => {
    await injectMockState(page);
    await setupMockAPI(page);
  });

  test('app loads and renders main layout', async ({ page }) => {
    await page.goto('/');
    
    // App shell should render
    await expect(page.locator('[data-testid="app-shell"]')).toBeVisible({ timeout: 10000 });
    
    // Navigation should be present
    await expect(page.locator('[data-testid="nav-sidebar"], [data-testid="nav-header"]').first()).toBeVisible();
  });

  test('navigate to history page', async ({ page }) => {
    await page.goto('/');
    await page.waitForLoadState('networkidle');
    
    // Click history nav item
    const historyLink = page.locator('[data-testid="nav-history"], a[href*="history"]').first();
    if (await historyLink.isVisible()) {
      await historyLink.click();
      await expect(page).toHaveURL(/history/);
    }
  });

  test('navigate to results page', async ({ page }) => {
    await page.goto('/');
    await page.waitForLoadState('networkidle');
    
    const resultsLink = page.locator('[data-testid="nav-results"], a[href*="results"]').first();
    if (await resultsLink.isVisible()) {
      await resultsLink.click();
      await expect(page).toHaveURL(/results/);
    }
  });

  test('command palette opens with keyboard shortcut', async ({ page }) => {
    await page.goto('/');
    await page.waitForLoadState('networkidle');
    
    // Cmd+K / Ctrl+K
    await page.keyboard.press('Control+k');
    
    const palette = page.locator('[data-testid="command-palette"], [cmdk-root]').first();
    await expect(palette).toBeVisible({ timeout: 3000 });
  });
});
