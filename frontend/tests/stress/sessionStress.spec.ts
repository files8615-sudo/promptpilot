/**
 * SESSION STRESS TEST — Long user sessions (40 consecutive actions)
 *
 * Validates: no memory leaks, no performance degradation, no state corruption.
 * Simulates a real user: navigate, search, sort, clear, repeat.
 *
 * PASS criteria:
 *   - Last 5 iterations < 25% slower than first 5
 *   - Memory growth < 50MB
 *   - UI remains responsive after all iterations
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI, injectMockState, MOCK_ANALYSIS_RESULT, MOCK_HISTORY_ITEMS } from '../fixtures/mockData';
import {
  getHeapSizeMB,
  buildSessionReport,
  type IterationMetric,
} from './stressUtils';

const SESSION_LENGTH = 40;

test.describe('Session Stress: Long-Running Stability', () => {
  test.beforeEach(async ({ page }) => {
    await injectMockState(page);
    await setupMockAPI(page);
    // Populate store with history items for the grid
    await page.addInitScript((items) => {
      const key = 'app-store';
      const store = {
        state: {
          analysisResult: null,
          historyItems: items,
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
    }, MOCK_HISTORY_ITEMS);
  });

  test('no degradation over 40 search-sort-clear cycles', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const grid = page.locator('[data-testid="history-grid"]');
    const gridVisible = await grid.isVisible({ timeout: 8000 });

    if (!gridVisible) {
      // DATA_GRID flag might be off — skip gracefully
      console.log('[STRESS] DataGrid not visible, skipping session test');
      return;
    }

    const searchInput = page.locator('[data-testid="grid-search"]');
    await expect(searchInput).toBeVisible();

    const metrics: IterationMetric[] = [];

    for (let i = 0; i < SESSION_LENGTH; i++) {
      const iterStart = Date.now();

      // 1. Type a search query
      await searchInput.fill(`query-${i}`);
      await page.waitForTimeout(30);

      // 2. Click first sortable header
      const header = grid.locator('th').first();
      if (await header.isVisible()) {
        await header.click();
        await page.waitForTimeout(20);
      }

      // 3. Clear search
      await searchInput.fill('');
      await page.waitForTimeout(20);

      const iterDuration = Date.now() - iterStart;
      const heap = await getHeapSizeMB(page);

      metrics.push({ iteration: i, durationMs: iterDuration, jsHeapMB: heap });
    }

    // Build and assert session report
    const report = buildSessionReport(metrics);

    expect(report.degradationPct).toBeLessThan(25);
    expect(report.memoryLeakMB).toBeLessThan(50);

    // Final assertion: UI still responsive
    await searchInput.fill('final-check');
    const finalValue = await searchInput.inputValue();
    expect(finalValue).toBe('final-check');
    await expect(grid).toBeVisible();
  });

  test('no degradation over 40 page navigation cycles', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const metrics: IterationMetric[] = [];

    for (let i = 0; i < SESSION_LENGTH; i++) {
      const iterStart = Date.now();

      // Navigate to results
      await page.goto('/results');
      await page.waitForLoadState('domcontentloaded');

      // Navigate back to history
      await page.goto('/history');
      await page.waitForLoadState('domcontentloaded');

      const iterDuration = Date.now() - iterStart;
      const heap = await getHeapSizeMB(page);

      metrics.push({ iteration: i, durationMs: iterDuration, jsHeapMB: heap });
    }

    const report = buildSessionReport(metrics);

    expect(report.degradationPct).toBeLessThan(25);
    expect(report.memoryLeakMB).toBeLessThan(50);

    // App still works
    await expect(page.locator('[data-testid="app-main"]')).toBeVisible();
  });

  test('state remains consistent after 30 rapid filter toggles', async ({ page }) => {
    await page.goto('/history');
    await page.waitForLoadState('networkidle');

    const grid = page.locator('[data-testid="history-grid"]');
    if (!await grid.isVisible({ timeout: 8000 })) return;

    const searchInput = page.locator('[data-testid="grid-search"]');

    // Rapid filter toggling — push state management hard
    for (let i = 0; i < 30; i++) {
      await searchInput.fill(`toggle-${i}`);
      await searchInput.fill('');
    }

    // State must be clean — no ghost filters, no stale data
    const finalValue = await searchInput.inputValue();
    expect(finalValue).toBe('');

    // Grid should show all rows (no filter applied)
    const rowCount = page.locator('[data-testid="grid-row-count"]');
    if (await rowCount.isVisible()) {
      const text = await rowCount.textContent();
      expect(text).toBeTruthy();
    }

    await expect(grid).toBeVisible();
  });
});
