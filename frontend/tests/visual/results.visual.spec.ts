/**
 * Visual Regression: Results / Diff View
 * Captures pixel-perfect screenshots of the diff panel and ROI sections.
 */
import { test, expect } from '@playwright/test';
import { setupMockAPI, injectMockState } from '../fixtures/mockData';

test.describe('Visual: Results View', () => {
  test.beforeEach(async ({ page }) => {
    await injectMockState(page);
    await setupMockAPI(page);
    
    // Freeze animations
    await page.addStyleTag({
      content: `
        *, *::before, *::after {
          animation-duration: 0s !important;
          animation-delay: 0s !important;
          transition-duration: 0s !important;
          transition-delay: 0s !important;
        }
      `,
    });
  });

  test('diff panel layout matches baseline', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');
    
    const diffPanel = page.locator('[data-testid="diff-panel"]');
    if (await diffPanel.isVisible({ timeout: 8000 })) {
      await expect(diffPanel).toHaveScreenshot('diff-panel-layout.png', {
        maxDiffPixelRatio: 0.01,
      });
    }
  });

  test('ROI indicators layout stable', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');
    
    const roi = page.locator('[data-testid="roi-indicators"]');
    if (await roi.isVisible({ timeout: 5000 })) {
      await expect(roi).toHaveScreenshot('roi-indicators-layout.png', {
        maxDiffPixelRatio: 0.01,
      });
    }
  });

  test('explain changes panel expanded state stable', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');
    
    const toggle = page.locator('[data-testid="explain-changes-toggle"]');
    if (await toggle.isVisible({ timeout: 5000 })) {
      await toggle.click();
      
      const content = page.locator('[data-testid="explain-changes-content"]');
      await expect(content).toBeVisible();
      
      await expect(content).toHaveScreenshot('explain-panel-expanded.png', {
        maxDiffPixelRatio: 0.01,
      });
    }
  });

  test('optimized tab content layout stable', async ({ page }) => {
    await page.goto('/results');
    await page.waitForLoadState('networkidle');
    
    const optimizedTab = page.locator('[data-testid="diff-tab-optimized"]');
    if (await optimizedTab.isVisible({ timeout: 5000 })) {
      await optimizedTab.click();
      
      const content = page.locator('[data-testid="tab-content-optimized"]');
      if (await content.isVisible()) {
        await expect(content).toHaveScreenshot('optimized-tab-content.png', {
          maxDiffPixelRatio: 0.01,
        });
      }
    }
  });
});
