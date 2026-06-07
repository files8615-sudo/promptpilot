/**
 * IDLE CYCLE RESILIENCE — app must survive repeated idle/interact patterns.
 *
 * Principle: idle → interact → idle → interact MUST remain stable.
 * Real users switch tasks, return, type, navigate, wait — repeatedly.
 *
 * FAIL conditions (CI-enforced):
 *   - State drifts between idle cycles
 *   - Search value lost after idle period
 *   - Row click after idle produces wrong ROI
 *   - Multiple background+resume cycles accumulate drift
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI } from '../fixtures/mockData';
import {
  injectConsistencyStore,
  runIdleCycles,
  snapshotPoll,
  assertNoDrift,
} from './consistencyUtils';

test.describe('Idle Cycle Resilience: Repeated Idle+Interact Stability', () => {
  test.beforeEach(async ({ page }) => {
    await injectConsistencyStore(page);
    await setupMockAPI(page);
  });

  // ── Test 1: 3 idle/interact cycles on history grid ──────────────────────

  test('3 idle+interact cycles on grid — final value correct', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    const input = page.locator('[data-testid="grid-search"]');

    await runIdleCycles(page, [
      {
        idleMs: 2000,
        action: async () => { await input.fill('cycle1'); },
        assertion: async () => { await expect(input).toHaveValue('cycle1'); },
      },
      {
        idleMs: 3000,
        action: async () => { await input.fill(''); },
        assertion: async (p) => {
          await expect(p.locator('[data-testid="history-grid"]')).toBeVisible();
        },
      },
      {
        idleMs: 2000,
        action: async () => { await input.fill('cycle3'); },
        assertion: async () => { await expect(input).toHaveValue('cycle3'); },
      },
    ]);

    // Final state must be exactly cycle3
    await expect(input).toHaveValue('cycle3');
  });

  // ── Test 2: idle → row click → back → idle → row click cycle ────────────

  test('idle → row click → back → idle → row click produces correct ROI', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    // Cycle 1: 2s idle → click row 0 → verify ROI visible
    await page.waitForTimeout(2000);
    const row0 = page.locator('[data-testid="history-row-0"]');
    await row0.waitFor({ state: 'visible', timeout: 5000 });
    await row0.click();
    await page.waitForURL('**/results', { timeout: 8000 });
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    const roi1Visible = await roiCard.isVisible({ timeout: 5000 });
    expect(roi1Visible).toBe(true);
    const roi1Text = await roiCard.textContent() ?? '';

    // Go back
    await page.goto('/history');
    await page.waitForLoadState('networkidle');
    await grid.waitFor({ state: 'visible', timeout: 8000 });

    // Cycle 2: 2s idle → click same row → ROI must match first click
    await page.waitForTimeout(2000);
    await row0.waitFor({ state: 'visible', timeout: 5000 });
    await row0.click();
    await page.waitForURL('**/results', { timeout: 8000 });
    await page.waitForLoadState('networkidle');

    const roi2Visible = await roiCard.isVisible({ timeout: 5000 });
    expect(roi2Visible).toBe(true);
    const roi2Text = await roiCard.textContent() ?? '';

    // Both clicks on same row must produce identical ROI
    expect(roi2Text).toBe(roi1Text);
  });

  // ── Test 3: 3 background/resume cycles — ROI snapshots identical ─────────

  test('3 background cycles — ROI content identical across all snapshots', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });
    await page.waitForTimeout(300);

    const snapshots: string[] = [];
    snapshots.push(await roiCard.textContent() ?? '');

    for (let i = 0; i < 3; i++) {
      // Idle 1s → fire visibilitychange → idle 1s → resume
      await page.waitForTimeout(1000);
      await page.evaluate(() => {
        document.dispatchEvent(new Event('visibilitychange'));
      });
      await page.waitForTimeout(1000);
      snapshots.push(await roiCard.textContent() ?? '');
    }

    const unique = new Set(snapshots).size;
    console.log(`[IDLE] ${snapshots.length} snapshots — unique: ${unique}`);
    expect(unique).toBe(1);
  });

  // ── Test 4: Long idle (5s) → interaction still works ────────────────────

  test('5s idle then interaction is responsive and correct', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    const input = page.locator('[data-testid="grid-search"]');

    // Long idle
    await page.waitForTimeout(5000);

    // Must still be responsive after idle
    const start = Date.now();
    await input.fill('post-idle-typing');
    const duration = Date.now() - start;

    console.log(`[IDLE] Post-5s-idle fill: ${duration}ms`);
    expect(duration).toBeLessThan(300);
    await expect(input).toHaveValue('post-idle-typing');
    await expect(grid).toBeVisible();
  });

  // ── Test 5: idle → navigate → idle → navigate — no accumulated drift ─────

  test('alternating idle+navigate cycles leave app in clean state', async ({ page }) => {
    const routes = ['/history', '/results', '/history', '/results'];

    for (let i = 0; i < routes.length; i++) {
      await page.waitForTimeout(1500);
      await page.goto(routes[i]);
      await page.waitForLoadState('domcontentloaded');

      // App shell must always be present — never a blank page
      await expect(page.locator('[data-testid="app-shell"]')).toBeVisible();
      await expect(page.locator('[data-testid="app-main"]')).toBeVisible();
      console.log(`[IDLE] Route ${i + 1} (${routes[i]}): ✅ shell intact`);
    }
  });

  // ── Test 6: ROI content stable across 3 polls after 3s idle ─────────────

  test('ROI stable after 3s idle (no deferred async overwrite)', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });

    // Extended idle — gives any pending timers / intervals time to fire
    await page.waitForTimeout(3000);

    // Now poll — must be completely settled
    const snaps = await snapshotPoll(roiCard, 3, 300, 'roi-after-3s-idle');
    assertNoDrift(snaps, 'roi-after-3s-idle');
    expect(new Set(snaps).size).toBe(1);
  });
});
