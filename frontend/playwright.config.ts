import { defineConfig, devices } from '@playwright/test';

/**
 * Playwright config — optimized for CI + local dev.
 * - Deterministic: frozen viewport, no animations, mocked APIs
 * - Fast: parallel workers, no retries in CI
 * - Visual regression: screenshot comparison on history + results
 */
export default defineConfig({
  testDir: './tests',
  outputDir: './tests/.results',

  /* Run tests in files in parallel */
  fullyParallel: true,

  /* Fail build on CI if test.only left in */
  forbidOnly: !!process.env.CI,

  /* Retries: 0 in CI (we want determinism), 1 locally */
  retries: process.env.CI ? 0 : 1,

  /* Max parallel workers */
  workers: process.env.CI ? 2 : undefined,

  /* Reporter */
  reporter: process.env.CI
    ? [['html', { open: 'never' }], ['github']]
    : [['html', { open: 'on-failure' }]],

  /* Shared settings */
  use: {
    /* Base URL — Vite dev server */
    baseURL: 'http://localhost:5173',

    /* Deterministic viewport */
    viewport: { width: 1280, height: 720 },

    /* Screenshot + trace on failure only (saves CI time) */
    screenshot: 'only-on-failure',
    trace: 'on-first-retry',

    /* Disable animations for visual regression stability */
    actionTimeout: 10000,
    navigationTimeout: 15000,
  },

  /* Visual regression: tolerance for anti-aliasing differences */
  expect: {
    toHaveScreenshot: {
      maxDiffPixelRatio: 0.01,       // 1% pixel tolerance
      threshold: 0.2,                // color channel tolerance
      animations: 'disabled',        // freeze animations for screenshots
    },
  },

  /* Projects = browser targets */
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
    /* Optional: add Firefox/Safari for cross-browser regression
    {
      name: 'firefox',
      use: { ...devices['Desktop Firefox'] },
    },
    */
  ],

  /* Dev server: start Vite if nothing is already running on 5173.
     In CI the workflow serves the production build first, so
     reuseExistingServer:true lets Playwright attach to that process
     instead of trying to start a second server. */
  webServer: {
    command: 'npm run dev',
    url: 'http://localhost:5173',
    reuseExistingServer: true,
    timeout: 60000,
  },
});
