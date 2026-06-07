/**
 * VALUE STABILITY — ROI content must remain identical after initial render.
 *
 * Principle: Value visible ≠ Value stable
 *            Value stable = no flicker, no regression, no async overwrite
 *
 * FAIL conditions (CI-enforced):
 *   - ROI text changes after initial render
 *   - DOM mutation count is non-zero after stability window
 *   - Any snapshot in a 5-poll series differs from the first
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI } from '../fixtures/mockData';
import {
  injectFullStore,
  pollTextContent,
  assertAllSnapshotsEqual,
  countDOMMutations,
  captureTextSnapshot,
} from './stabilityUtils';

test.describe('Value Stability: ROI Must Not Flicker', () => {
  test.beforeEach(async ({ page }) => {
    await injectFullStore(page);
    await setupMockAPI(page);
  });

  // ── Test 1: Basic stability after 800ms ─────────────────────────────────

  test('ROI text is identical before and after 800ms settle window', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });

    const before = await captureTextSnapshot(roiCard, 'initial');

    // Give all async effects (hydration, deferred values, workers) time to settle
    await page.waitForTimeout(800);

    const after = await captureTextSnapshot(roiCard, 'after-800ms');

    expect(after).toBe(before);
  });

  // ── Test 2: 5-snapshot mutation guard (200ms intervals) ─────────────────

  test('ROI values do not flicker across 5 polls at 200ms intervals', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });

    // Wait for initial render to settle
    await page.waitForTimeout(200);

    const snapshots = await pollTextContent(roiCard, 5, 200);

    // All 5 snapshots must be identical — any diff = flicker
    assertAllSnapshotsEqual(snapshots);
    expect(new Set(snapshots.map((s) => s.text)).size).toBe(1);
  });

  // ── Test 3: DOM MutationObserver after stabilization ────────────────────

  test('ROI card DOM has zero mutations after 500ms settle', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });

    // Allow initial hydration/effects to fire first
    await page.waitForTimeout(500);

    // Now observe — should be silent
    const mutations = await countDOMMutations(page, '[data-testid="roi-card"]', 800);

    console.log(`[STABILITY] Post-settle mutations: ${mutations}`);
    // Zero mutations expected after the app has stabilised
    expect(mutations).toBe(0);
  });

  // ── Test 4: ROI pill values are non-empty and contain expected patterns ──

  test('ROI pills contain valid, non-empty values', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });

    const tokenPill = page.locator('[data-testid="roi-pill-tokens"]');
    const costPill = page.locator('[data-testid="roi-pill-cost"]');

    if (await tokenPill.isVisible()) {
      const tokenText = await tokenPill.textContent() ?? '';
      expect(tokenText.trim()).not.toBe('');
      expect(tokenText).toMatch(/\d+%/);
      console.log(`[STABILITY] Token pill: "${tokenText.trim()}"`);
    }

    if (await costPill.isVisible()) {
      const costText = await costPill.textContent() ?? '';
      expect(costText.trim()).not.toBe('');
      expect(costText).toMatch(/\$/);
      console.log(`[STABILITY] Cost pill: "${costText.trim()}"`);
    }
  });

  // ── Test 5: ROI remains identical across 3 re-paints (rAF tick) ─────────

  test('ROI content survives 3 animation-frame ticks without change', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });

    // Wait for initial render
    await page.waitForTimeout(300);

    const initial = await roiCard.textContent() ?? '';

    // Advance 3 rAF ticks via JS — forces React scheduler to flush any pending work
    await page.evaluate(() =>
      new Promise<void>((resolve) => {
        let ticks = 0;
        const tick = () => {
          ticks++;
          if (ticks < 3) requestAnimationFrame(tick);
          else resolve();
        };
        requestAnimationFrame(tick);
      })
    );

    const afterTicks = await roiCard.textContent() ?? '';
    expect(afterTicks).toBe(initial);
  });

  // ── Test 6: Score/badge content also stable ──────────────────────────────

  test('diff panel header content does not mutate after render', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const diffPanel = page.locator('[data-testid="diff-panel"]');
    if (!await diffPanel.isVisible({ timeout: 5000 })) return;

    await page.waitForTimeout(400);

    const snapshots = await pollTextContent(diffPanel, 3, 300);
    assertAllSnapshotsEqual(snapshots);
  });
});
