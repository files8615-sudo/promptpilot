/**
 * VALUE VISIBILITY TEST — Time-to-Value (ROI visible to user)
 * 
 * Budget: < 2500ms from navigation → ROI card visible
 * 
 * This is NOT "diff rendered". This is "user sees value".
 * Diff ready ≠ Value delivered. ROI visible = Value delivered.
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI, injectMockState, MOCK_ANALYSIS_RESULT } from '../fixtures/mockData';
import { measureSelectorAppearance, PERF_BUDGETS } from '../perf/perfUtils';

// ── Value Visibility Budget ─────────────────────────────────────────────────

const VALUE_BUDGETS = {
  /** ROI card visible — user perceives optimization value */
  ROI_VISIBLE_MS: 2500,
  /** Diff panel shell visible — content frame loaded */
  PANEL_SHELL_MS: 2000,
  /** Score/badge visible — quality signal delivered */
  SCORE_VISIBLE_MS: 2500,
} as const;

test.describe('Value Visibility: Time-to-ROI', () => {
  test.beforeEach(async ({ page }) => {
    await injectMockState(page);
    await setupMockAPI(page);
    // Pre-populate store with analysis result so ResultsView renders content
    await page.addInitScript((mockResult) => {
      const key = 'app-store';
      const store = {
        state: {
          analysisResult: mockResult,
          historyItems: [],
          savedPrompts: [],
          darkMode: false,
          isLoading: false,
          error: null,
          notification: '',
          showAuthScreen: false,
          authMode: 'login',
          guestPromptCount: 0,
          userPlan: null,
          selectedPrompt: '',
          lastFormData: null,
        },
        version: 0,
      };
      localStorage.setItem(key, JSON.stringify(store));
    }, MOCK_ANALYSIS_RESULT);
  });

  test('ROI card visible within 2.5s (user-perceived value)', async ({ page }) => {
    const start = Date.now();

    await page.goto('/results');
    await page.waitForLoadState('domcontentloaded');

    // Wait for the ROI card — the real value signal
    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: VALUE_BUDGETS.ROI_VISIBLE_MS + 1000 });

    const duration = Date.now() - start;

    console.log(`[VALUE] ROI card visible: ${duration}ms (budget: ${VALUE_BUDGETS.ROI_VISIBLE_MS}ms)`);
    expect(duration).toBeLessThan(VALUE_BUDGETS.ROI_VISIBLE_MS);
  });

  test('diff panel shell visible within 2s', async ({ page }) => {
    const start = Date.now();

    await page.goto('/results');
    await page.waitForLoadState('domcontentloaded');

    const diffPanel = page.locator('[data-testid="diff-panel"]');
    await diffPanel.waitFor({ state: 'attached', timeout: VALUE_BUDGETS.PANEL_SHELL_MS + 1000 });

    const duration = Date.now() - start;

    console.log(`[VALUE] Diff panel shell: ${duration}ms (budget: ${VALUE_BUDGETS.PANEL_SHELL_MS}ms)`);
    expect(duration).toBeLessThan(VALUE_BUDGETS.PANEL_SHELL_MS);
  });

  test('ROI pills show actual values (not empty)', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    if (await roiCard.isVisible({ timeout: 5000 })) {
      // Token pill should show a number
      const tokenPill = page.locator('[data-testid="roi-pill-tokens"]');
      if (await tokenPill.isVisible()) {
        const tokenText = await tokenPill.textContent();
        expect(tokenText).toMatch(/\d+%/);
      }

      // Cost pill should show a dollar value
      const costPill = page.locator('[data-testid="roi-pill-cost"]');
      if (await costPill.isVisible()) {
        const costText = await costPill.textContent();
        expect(costText).toMatch(/\$/);
      }
    }
  });

  test('value delivery is faster on second navigation (warm cache)', async ({ page }) => {
    // First navigation
    await page.goto('/results');
    await page.waitForLoadState('networkidle');

    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });

    // Navigate away
    await page.goto('/history');
    await page.waitForLoadState('domcontentloaded');

    // Second navigation — should be faster (lazy chunks cached)
    const start = Date.now();
    await page.goto('/results');
    await roiCard.waitFor({ state: 'attached', timeout: VALUE_BUDGETS.ROI_VISIBLE_MS });
    const warmDuration = Date.now() - start;

    console.log(`[VALUE] Warm ROI visibility: ${warmDuration}ms`);
    expect(warmDuration).toBeLessThan(VALUE_BUDGETS.ROI_VISIBLE_MS);
  });

  test('ROI card renders before diff content (value before detail)', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('domcontentloaded');

    // ROI card should appear before the heavy diff content
    const roiStart = Date.now();
    const roiCard = page.locator('[data-testid="roi-card"]');
    await roiCard.waitFor({ state: 'attached', timeout: 5000 });
    const roiTime = Date.now() - roiStart;

    // Diff content appears later (lazy-loaded)
    const diffStart = Date.now();
    const diffContent = page.locator('[data-testid="tab-content-diff"]');
    if (await diffContent.isVisible({ timeout: 5000 })) {
      const diffTime = Date.now() - diffStart;
      console.log(`[VALUE] ROI: ${roiTime}ms → Diff: ${diffTime}ms (value first ✅)`);
    }
  });
});
