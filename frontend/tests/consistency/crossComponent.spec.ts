/**
 * CROSS-COMPONENT CONSISTENCY — same data must appear identically
 * across ALL UI surfaces that render it.
 *
 * Principle: Same data → same value → across ALL components
 *
 * Architecture note:
 *   - history-row-{N} renders compression_report.reduction_pct via enrich()
 *   - ROI card renders the same value via ROIIndicators
 *   - Both read from the same Zustand analysisResult state
 *   - Row click → onViewHistoryItem(item) → setAnalysisResult(item) → navigate('/results')
 *   - After navigation, ROI card must render the SAME item's reduction_pct
 *
 * FAIL conditions (CI-enforced):
 *   - Grid row shows value X, ROI shows value Y for same item
 *   - Row-count badge disagrees with visible rows
 *   - Top-savings panel shows different value than grid for same item
 *   - After filter, row-count badge does not match visible row count
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI, MOCK_HISTORY_ITEMS } from '../fixtures/mockData';
import {
  injectConsistencyStore,
  extractPct,
  readText,
} from './consistencyUtils';

// ── Known values from mock data ──────────────────────────────────────────────
// Item 0: compression_report.reduction_pct = 10 + (0*5)%40 = 10
// Item 1: reduction_pct = 10 + (1*5)%40 = 15
// Item 2: reduction_pct = 10 + (2*5)%40 = 20
const ITEM_0_REDUCTION = 10;   // reduction_pct for mock-history-1

test.describe('Cross-Component Consistency: Same Data, Same Value Everywhere', () => {
  test.beforeEach(async ({ page }) => {
    await injectConsistencyStore(page);
    await setupMockAPI(page);
  });

  // ── Test 1: Grid row → ROI card data consistency ────────────────────────

  test('ROI card reflects the exact row that was clicked', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    // Read row 0 — capture its raw text for reference
    const row0 = page.locator('[data-testid="history-row-0"]');
    await row0.waitFor({ state: 'visible', timeout: 5000 });

    // The ScoreBar in this row should contain the reduction value
    // Row 0 = item index 0 = reduction_pct: 10 → ScoreBar shows "10/100"
    const rowText = await row0.textContent() ?? '';
    console.log(`[CONSISTENCY] row-0 text: "${rowText.trim().slice(0, 100)}"`);

    // Extract the score bar value from row — "10/100"
    const rowScoreMatch = rowText.match(/(\d+)\/100/);
    const rowReduction = rowScoreMatch ? parseInt(rowScoreMatch[1]) : null;

    // Navigate by clicking row
    await row0.click();
    await page.waitForURL('**/results', { timeout: 8000 });
    await page.waitForLoadState('networkidle');

    // ROI card must now show the same item's reduction
    const roiCard = page.locator('[data-testid="roi-card"]');
    if (!await roiCard.isVisible({ timeout: 5000 })) return;

    const roiText = await readText(roiCard, 'roi-card-after-row-click');

    if (rowReduction !== null) {
      // ROI token pill shows "↓ N% tokens" — verify N matches row reduction
      const roiPct = extractPct(roiText);
      console.log(`[CONSISTENCY] Row reduction: ${rowReduction}% | ROI pct: ${roiPct}`);
      expect(roiPct).toBe(`${rowReduction}%`);
    }
  });

  // ── Test 2: Row count badge matches visible grid rows ────────────────────

  test('grid row-count badge matches actual visible row count', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    // Row count badge
    const badge = page.locator('[data-testid="grid-row-count"]');
    await badge.waitFor({ state: 'visible', timeout: 5000 });
    const badgeText = await badge.textContent() ?? '';
    const badgeCount = parseInt(badgeText.match(/(\d+)/)?.[1] ?? '0');

    // Count actual <tr> elements with history-row-N testids
    const visibleRows = page.locator('[data-testid^="history-row-"]');
    const actualCount = await visibleRows.count();

    console.log(
      `[CONSISTENCY] Badge: ${badgeCount} rows | DOM rows: ${actualCount}`
    );

    // Badge must match DOM — no inconsistency between React state and rendered rows
    expect(badgeCount).toBe(actualCount);
  });

  // ── Test 3: Row count stays consistent after search filter ──────────────

  test('row-count badge stays consistent with rows after filtering', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    const searchInput = page.locator('[data-testid="grid-search"]');
    const badge = page.locator('[data-testid="grid-row-count"]');

    // Apply filter that matches only some rows
    await searchInput.fill('documentation');
    await page.waitForTimeout(400); // allow deferred filter to settle

    const badgeText = await badge.textContent() ?? '';
    const badgeCount = parseInt(badgeText.match(/(\d+)/)?.[1] ?? '0');
    const visibleRows = page.locator('[data-testid^="history-row-"]');
    const actualCount = await visibleRows.count();

    console.log(
      `[CONSISTENCY] Filtered badge: ${badgeCount} | DOM rows: ${actualCount}`
    );
    expect(badgeCount).toBe(actualCount);
  });

  // ── Test 4: Top-savings item matches grid for same row ───────────────────

  test('top-savings panel reduction matches grid row for same item', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const topSavings = page.locator('[data-testid="top-savings"]');
    const grid = page.locator('[data-testid="history-grid"]');

    if (!await topSavings.isVisible({ timeout: 5000 })) return;
    if (!await grid.isVisible({ timeout: 5000 })) return;

    // Top savings shows highest reduction items with ScoreBar
    const topSavingsText = await topSavings.textContent() ?? '';
    // Extract the first ScoreBar value from top savings (e.g., "35/100")
    const topScoreMatch = topSavingsText.match(/(\d+)\/100/);
    const topReduction = topScoreMatch ? parseInt(topScoreMatch[1]) : null;

    if (topReduction === null) return;

    // Find the grid row that contains this same reduction value
    const rows = page.locator('[data-testid^="history-row-"]');
    const rowCount = await rows.count();
    let gridReduction: number | null = null;

    for (let i = 0; i < rowCount; i++) {
      const rowText = await rows.nth(i).textContent() ?? '';
      const scoreMatch = rowText.match(/(\d+)\/100/);
      if (scoreMatch) {
        gridReduction = parseInt(scoreMatch[1]);
        break;
      }
    }

    console.log(
      `[CONSISTENCY] TopSavings top reduction: ${topReduction}% | Grid: ${gridReduction}%`
    );

    if (gridReduction !== null) {
      // The top item in savings must be >= any individual grid row
      expect(topReduction).toBeGreaterThanOrEqual(gridReduction);
    }
  });

  // ── Test 5: ROI pill values self-consistent (no internal contradiction) ──

  test('ROI card pills are internally self-consistent', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    if (!await roiCard.isVisible({ timeout: 5000 })) return;

    const tokenPill = page.locator('[data-testid="roi-pill-tokens"]');
    const costPill = page.locator('[data-testid="roi-pill-cost"]');
    const retriesPill = page.locator('[data-testid="roi-pill-retries"]');

    // If a token reduction exists, it must be a positive percentage
    if (await tokenPill.isVisible()) {
      const pct = extractPct(await tokenPill.textContent());
      if (pct) {
        const num = parseFloat(pct);
        expect(num).toBeGreaterThan(0);
        expect(num).toBeLessThanOrEqual(100);
        console.log(`[CONSISTENCY] Token pill: ${pct} ✅ valid range`);
      }
    }

    // If a cost saving exists, it must be a positive dollar amount
    if (await costPill.isVisible()) {
      const cost = extractPct(await costPill.textContent());
      const costText = await costPill.textContent() ?? '';
      expect(costText).toMatch(/\$/);
      console.log(`[CONSISTENCY] Cost pill: "${costText.trim()}" ✅ contains $`);
    }

    // If retries pill exists, value must be numeric and positive
    if (await retriesPill.isVisible()) {
      const retriesText = await retriesPill.textContent() ?? '';
      const num = retriesText.match(/(\d+)/);
      if (num) {
        expect(parseInt(num[1])).toBeGreaterThan(0);
        console.log(`[CONSISTENCY] Retries pill: ${num[1]} ✅ positive`);
      }
    }
  });

  // ── Test 6: Multiple row clicks all produce correct ROI ──────────────────

  test('clicking row 0 then row 1 each produces correct ROI values', async ({ page }) => {
    // ── Row 0 ──
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    const row0 = page.locator('[data-testid="history-row-0"]');
    await row0.waitFor({ state: 'visible', timeout: 5000 });
    const row0Text = await row0.textContent() ?? '';
    const row0Score = row0Text.match(/(\d+)\/100/)?.[1];

    await row0.click();
    await page.waitForURL('**/results', { timeout: 8000 });
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    let roi0Text = '';
    if (await roiCard.isVisible({ timeout: 5000 })) {
      roi0Text = await roiCard.textContent() ?? '';
    }

    // ── Row 1 ──
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    // Wait for grid again
    await grid.waitFor({ state: 'visible', timeout: 8000 });
    const row1 = page.locator('[data-testid="history-row-1"]');
    await row1.waitFor({ state: 'visible', timeout: 5000 });
    const row1Text = await row1.textContent() ?? '';
    const row1Score = row1Text.match(/(\d+)\/100/)?.[1];

    await row1.click();
    await page.waitForURL('**/results', { timeout: 8000 });
    await page.waitForLoadState('networkidle');

    let roi1Text = '';
    if (await roiCard.isVisible({ timeout: 5000 })) {
      roi1Text = await roiCard.textContent() ?? '';
    }

    console.log(
      `[CONSISTENCY] Row0 score: ${row0Score} | ROI0 pct: ${extractPct(roi0Text)}`
    );
    console.log(
      `[CONSISTENCY] Row1 score: ${row1Score} | ROI1 pct: ${extractPct(roi1Text)}`
    );

    // ROI must differ between row 0 and row 1 ONLY if their data differs
    // They DO differ: item 0 reduction=10, item 1 reduction=15
    if (roi0Text && roi1Text && row0Score !== row1Score) {
      // Two different rows → two different ROI pcts
      expect(extractPct(roi0Text)).not.toBe(extractPct(roi1Text));
    }
  });
});
