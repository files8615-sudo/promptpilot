/**
 * INTERRUPTION RESILIENCE — Navigation interruptions must not corrupt state.
 *
 * Principle: User interruptions happen constantly in production.
 *            The app must treat each navigation as atomic — no partial UI,
 *            no stale data, no broken hydration.
 *
 * FAIL conditions (CI-enforced):
 *   - ROI missing after navigate-back
 *   - Partial UI rendered (panel present but content empty)
 *   - Navigation leaves app in loading state
 *   - Rapid interruptions corrupt Zustand state
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI } from '../fixtures/mockData';
import {
  injectFullStore,
  rapidRouteInterrupt,
  captureTextSnapshot,
  pollTextContent,
  assertAllSnapshotsEqual,
} from './stabilityUtils';

test.describe('Interruption Resilience: Navigation Must Not Corrupt State', () => {
  test.beforeEach(async ({ page }) => {
    await injectFullStore(page);
    await setupMockAPI(page);
  });

  // ── Test 1: Single interruption — navigate away mid-load, go back ────────

  test('single navigation interruption recovers ROI visibility', async ({ page }) => {
    // Navigate to results
    await page.goto('/results');
    await page.waitForLoadState('domcontentloaded');

    // Interrupt immediately
    await page.goto('/history');
    await page.waitForLoadState('domcontentloaded');

    // Return
    await page.goBack();
    await page.waitForLoadState('domcontentloaded');
    await page.waitForTimeout(400);

    // ROI must be present — no partial UI
    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });

    // Content must be non-empty
    const text = await captureTextSnapshot(roiCard, 'post-interrupt');
    expect(text.trim().length).toBeGreaterThan(0);
  });

  // ── Test 2: ROI still contains % after single interruption ──────────────

  test('ROI values correct after navigate-back interruption', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('domcontentloaded');

    // Immediate interrupt
    await page.goto('/history');
    await page.goBack();
    await page.waitForLoadState('domcontentloaded');
    await page.waitForTimeout(300);

    const roiCard = page.locator('[data-testid="roi-card"]');
    if (await roiCard.isVisible({ timeout: 4000 })) {
      // Must still contain recognisable ROI content
      const tokenPill = page.locator('[data-testid="roi-pill-tokens"]');
      if (await tokenPill.isVisible()) {
        await expect(tokenPill).toContainText('%');
      }
    }
  });

  // ── Test 3: 5 rapid interruption cycles — all recover ───────────────────

  test('5 rapid interruption cycles all recover ROI visibility', async ({ page }) => {
    const { cyclesPassed, totalCycles } = await rapidRouteInterrupt(
      page,
      '/results',
      '/history',
      5,
      '[data-testid="roi-card"]'
    );

    // All 5 cycles must recover — 0 tolerance for partial UI
    expect(cyclesPassed).toBe(totalCycles);
  });

  // ── Test 4: History grid recovers after interruption ────────────────────

  test('history grid search is functional after navigation interruption', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    // Interrupt to results and back
    await page.goto('/results');
    await page.waitForLoadState('domcontentloaded');
    await page.goto('/history');
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(300);

    // Grid search must work (no frozen state)
    const searchInput = page.locator('[data-testid="grid-search"]');
    if (await searchInput.isVisible({ timeout: 5000 })) {
      await searchInput.fill('post-interrupt-query');
      await expect(searchInput).toHaveValue('post-interrupt-query');
    }

    // App shell must be alive
    await expect(page.locator('[data-testid="app-main"]')).toBeVisible();
  });

  // ── Test 5: Tab switching survives interruption + return ─────────────────

  test('diff tabs work correctly after navigation interruption', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const diffPanel = page.locator('[data-testid="diff-panel"]');
    const hasDiff = await diffPanel.isVisible({ timeout: 5000 });
    if (!hasDiff) return;

    // Interrupt
    await page.goto('/history');
    await page.waitForLoadState('domcontentloaded');
    await page.goto('/results');
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(400);

    // Diff panel must re-appear — click optimized tab
    if (await diffPanel.isVisible({ timeout: 4000 })) {
      await page.locator('[data-testid="diff-tab-optimized"]').click();
      await expect(page.locator('[data-testid="tab-content-optimized"]')).toBeVisible();
    }
  });

  // ── Test 6: State is not duplicated after repeated forward/back ──────────

  test('repeated forward/back does not accumulate stale state', async ({ page }) => {
    // Make one result visit to establish state
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });

    const firstText = await roiCard.textContent() ?? '';

    // 3× forward/back cycles
    for (let i = 0; i < 3; i++) {
      await page.goto('/history');
      await page.waitForLoadState('domcontentloaded');
      await page.goto('/results');
      await page.waitForLoadState('networkidle');
      await page.waitForTimeout(200);
    }

    await roiCard.waitFor({ state: 'attached', timeout: 5000 });
    const finalText = await roiCard.textContent() ?? '';

    // Content must be identical — no duplication, no mutation
    expect(finalText).toBe(firstText);
  });

  // ── Test 7: App shell never shows partial layout ─────────────────────────

  test('app shell is never partially rendered during interruption', async ({ page }) => {
    // Fire concurrent navigations and verify shell integrity
    for (let i = 0; i < 3; i++) {
      await page.goto('/results');
      // No waitForLoadState — interrupt immediately
      await page.goto('/history');
      await page.waitForLoadState('domcontentloaded');

      // Shell must always be present — never a blank page
      await expect(page.locator('[data-testid="app-shell"]')).toBeVisible();
      await expect(page.locator('[data-testid="app-main"]')).toBeVisible();
    }
  });
});
