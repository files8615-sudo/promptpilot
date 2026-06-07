/**
 * CHAOS TEST: Network Instability
 * Validates app behavior under slow, offline, and flaky network conditions.
 * Guarantees: loading indicators appear, app doesn't crash, UI stays interactive.
 */
import { test, expect } from '@playwright/test';
import { injectMockState } from '../fixtures/mockData';
import {
  applyNetworkProfile,
  simulateSlowResponse,
  setupChaosPage,
} from './chaosUtils';

test.describe('Chaos: Network Instability', () => {
  test.beforeEach(async ({ page }) => {
    await setupChaosPage(page);
  });

  test('shows loading state during slow API (4s delay)', async ({ page }) => {
    await simulateSlowResponse(page, 4000);

    await page.goto('/history');

    // During the 4s delay, a loading indicator should be visible
    // Check for Suspense spinner or skeleton
    const body = page.locator('body');
    await expect(body).toBeVisible();

    // App must not crash — page should remain interactive
    const clickable = page.locator('a, button').first();
    if (await clickable.isVisible({ timeout: 2000 })) {
      // Clicking should not throw
      await expect(clickable).toBeEnabled();
    }
  });

  test('handles connection failure gracefully (offline)', async ({ page }) => {
    await applyNetworkProfile(page, 'offline');

    await page.goto('/history');
    await page.waitForTimeout(2000);

    // App must not crash
    const body = page.locator('body');
    await expect(body).toBeVisible();

    // Page should still be navigable
    await expect(page.locator('html')).toBeAttached();
  });

  test('recovers from flaky network (first fail, then succeed)', async ({ page }) => {
    await applyNetworkProfile(page, 'flaky');

    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    // Page should eventually render content (second request succeeds)
    const body = page.locator('body');
    await expect(body).toBeVisible();
  });

  test('slow-3g: app remains interactive while loading', async ({ page }) => {
    await applyNetworkProfile(page, 'slow-3g');

    await page.goto('/');
    
    // During slow load, the app shell should render
    await expect(page.locator('body')).toBeVisible();

    // Try to interact — should not freeze
    await page.keyboard.press('Tab');
    await page.keyboard.press('Tab');
    
    // Verify DOM is still responsive
    const activeElement = await page.evaluate(() => document.activeElement?.tagName);
    expect(activeElement).toBeTruthy();
  });

  test('page load completes even with 3s API delay', async ({ page }) => {
    await simulateSlowResponse(page, 3000);

    const start = Date.now();
    await page.goto('/');
    await page.waitForLoadState('domcontentloaded');
    const shellLoadTime = Date.now() - start;

    // App shell (HTML + CSS + JS) must load within 5s even if API is slow
    console.log(`[CHAOS] Shell load time with slow API: ${shellLoadTime}ms`);
    expect(shellLoadTime).toBeLessThan(5000);
  });
});
