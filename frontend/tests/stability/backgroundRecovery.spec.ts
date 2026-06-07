/**
 * BACKGROUND LIFECYCLE RECOVERY — App must resume correctly after tab pause.
 *
 * Principle: Tab inactive ≠ Tab dead.
 *            On resume: UI must match pre-background state exactly.
 *            No state reset, no stale values, no re-render corruption.
 *
 * FAIL conditions (CI-enforced):
 *   - ROI missing after tab resume
 *   - Input value changed after background
 *   - App crashes on visibilitychange event
 *   - Data re-fetches overwrite local state with wrong values
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI } from '../fixtures/mockData';
import {
  injectFullStore,
  simulateTabBackground,
  captureTextSnapshot,
  pollTextContent,
  assertAllSnapshotsEqual,
} from './stabilityUtils';

test.describe('Background Recovery: Lifecycle Events Must Not Break State', () => {
  test.beforeEach(async ({ page }) => {
    await injectFullStore(page);
    await setupMockAPI(page);
  });

  // ── Test 1: ROI survives tab backgrounding ───────────────────────────────

  test('ROI card visible after tab goes background and returns', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });

    await captureTextSnapshot(roiCard, 'pre-background');

    // Simulate 2s background pause
    await simulateTabBackground(page, 2000);

    // ROI must still be present
    await roiCard.waitFor({ state: 'attached', timeout: 3000 });
    await expect(roiCard).toBeVisible();
  });

  // ── Test 2: ROI content unchanged after background ───────────────────────

  test('ROI content is identical before and after background pause', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });
    await page.waitForTimeout(300);

    const before = await captureTextSnapshot(roiCard, 'pre-background');

    await simulateTabBackground(page, 2000);

    const after = await captureTextSnapshot(roiCard, 'post-background');

    // Must be byte-identical — no async rewrite on focus
    expect(after).toBe(before);
  });

  // ── Test 3: Input value preserved after background ───────────────────────

  test('grid search value preserved after background pause', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const searchInput = page.locator('[data-testid="grid-search"]');
    if (!await searchInput.isVisible({ timeout: 5000 })) return;

    await searchInput.fill('before-background-value');
    await expect(searchInput).toHaveValue('before-background-value');

    // Background for 2s (simulates user switching apps briefly)
    await simulateTabBackground(page, 2000);

    // Value must be preserved — no React state reset
    await expect(searchInput).toHaveValue('before-background-value');
  });

  // ── Test 4: App shell does not crash on visibilitychange event ───────────

  test('app shell survives raw visibilitychange event without crash', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    // Fire raw event without wrapper — tests production behavior exactly
    await page.evaluate(() => {
      document.dispatchEvent(new Event('visibilitychange'));
    });

    await page.waitForTimeout(500);

    // App must still be alive
    await expect(page.locator('[data-testid="app-shell"]')).toBeVisible();
    await expect(page.locator('[data-testid="app-main"]')).toBeVisible();
  });

  // ── Test 5: Multiple background cycles don't accumulate drift ────────────

  test('3 background cycles — ROI content identical across all', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });
    await page.waitForTimeout(300);

    const snapshots = [];
    snapshots.push(await roiCard.textContent() ?? '');

    // 3 background/resume cycles
    for (let i = 0; i < 3; i++) {
      await simulateTabBackground(page, 500);
      await page.waitForTimeout(100);
      snapshots.push(await roiCard.textContent() ?? '');
    }

    // All 4 snapshots (1 initial + 3 post-resume) must be identical
    const uniqueValues = new Set(snapshots);
    console.log(
      `[STABILITY] ${snapshots.length} lifecycle snapshots — unique values: ${uniqueValues.size}`
    );
    expect(uniqueValues.size).toBe(1);
  });

  // ── Test 6: Background during tab switch doesn't corrupt tab state ────────

  test('active diff tab is correct after background resume', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const diffPanel = page.locator('[data-testid="diff-panel"]');
    if (!await diffPanel.isVisible({ timeout: 5000 })) return;

    // Switch to optimized tab
    await page.locator('[data-testid="diff-tab-optimized"]').click();
    await expect(page.locator('[data-testid="tab-content-optimized"]')).toBeVisible();

    // Background pause
    await simulateTabBackground(page, 1000);

    // Optimized tab content must still be visible — not reset to default
    await expect(page.locator('[data-testid="tab-content-optimized"]')).toBeVisible();
  });

  // ── Test 7: Resume + immediate interaction works ──────────────────────────

  test('immediate typing after background resume is not blocked', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const searchInput = page.locator('[data-testid="grid-search"]');
    if (!await searchInput.isVisible({ timeout: 5000 })) return;

    // Background
    await simulateTabBackground(page, 1500);

    // Immediately type after resume — must not be blocked/frozen
    const start = Date.now();
    await searchInput.fill('post-resume-typing');
    const duration = Date.now() - start;

    console.log(`[STABILITY] Post-resume input fill: ${duration}ms`);

    // Must respond immediately (< 200ms — generous for post-resume)
    expect(duration).toBeLessThan(200);
    await expect(searchInput).toHaveValue('post-resume-typing');
  });

  // ── Test 8: Long background (10s) full recovery ───────────────────────────

  test('app fully recovers after 10s background (extended idle)', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });
    const before = await roiCard.textContent() ?? '';

    // 10s simulates user switching to another app for a while
    await simulateTabBackground(page, 10000);

    // Full recovery check
    await expect(page.locator('[data-testid="app-shell"]')).toBeVisible();
    await expect(roiCard).toBeVisible();

    const after = await roiCard.textContent() ?? '';
    expect(after).toBe(before);
  });
});
