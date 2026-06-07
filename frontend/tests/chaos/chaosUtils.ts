/**
 * Chaos test utilities — simulate real-world network and API instability.
 * Deterministic and CI-safe (no randomness, fixed delays).
 */
import { type Page, type Route } from '@playwright/test';
import { MOCK_ANALYSIS_RESULT, MOCK_HISTORY_ITEMS, injectMockState } from '../fixtures/mockData';

// ── Network Profiles ──────────────────────────────────────────────────────────

export type NetworkProfile = 'fast' | 'slow-3g' | 'offline' | 'flaky';

const DELAY_MAP: Record<NetworkProfile, number> = {
  'fast': 0,
  'slow-3g': 4000,
  'offline': -1,      // will abort
  'flaky': 2000,      // intermittent
};

/**
 * Applies a network profile to all API routes.
 * - 'fast': no delay
 * - 'slow-3g': 4s delay on every request
 * - 'offline': all requests abort
 * - 'flaky': first request fails, subsequent succeed
 */
export async function applyNetworkProfile(page: Page, profile: NetworkProfile): Promise<void> {
  const delay = DELAY_MAP[profile];
  let requestCount = 0;

  await page.route('**/api/**', async (route: Route) => {
    requestCount++;

    if (profile === 'offline') {
      await route.abort('connectionfailed');
      return;
    }

    if (profile === 'flaky' && requestCount <= 1) {
      await route.fulfill({ status: 503, body: 'Service Unavailable' });
      return;
    }

    if (delay > 0) {
      await new Promise((r) => setTimeout(r, delay));
    }

    // Determine response based on URL
    const url = route.request().url();
    if (url.includes('/analyze') || url.includes('/results')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(MOCK_ANALYSIS_RESULT),
      });
    } else if (url.includes('/history') || url.includes('/analyses')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(MOCK_HISTORY_ITEMS),
      });
    } else {
      await route.fulfill({ status: 200, contentType: 'application/json', body: '{"ok":true}' });
    }
  });
}

/**
 * Simulates API returning a 500 error for specific endpoints.
 */
export async function simulateServerError(
  page: Page,
  urlPattern: string = '**/api/**',
  statusCode: number = 500
): Promise<void> {
  await page.route(urlPattern, async (route: Route) => {
    await route.fulfill({
      status: statusCode,
      contentType: 'application/json',
      body: JSON.stringify({ error: 'Internal Server Error', status: statusCode }),
    });
  });
}

/**
 * Simulates API returning partial/corrupted data.
 */
export async function simulateCorruptedResponse(
  page: Page,
  urlPattern: string = '**/api/**'
): Promise<void> {
  await page.route(urlPattern, async (route: Route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ incomplete: true, data: null }),
    });
  });
}

/**
 * Simulates API returning valid data but after a specific delay.
 */
export async function simulateSlowResponse(
  page: Page,
  delayMs: number,
  urlPattern: string = '**/api/**'
): Promise<void> {
  await page.route(urlPattern, async (route: Route) => {
    await new Promise((r) => setTimeout(r, delayMs));
    const url = route.request().url();
    if (url.includes('/history') || url.includes('/analyses')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(MOCK_HISTORY_ITEMS),
      });
    } else {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(MOCK_ANALYSIS_RESULT),
      });
    }
  });
}

/**
 * Simulates a flaky API: fails N times, then succeeds.
 */
export async function simulateFlakyAPI(
  page: Page,
  failCount: number = 1,
  urlPattern: string = '**/api/**'
): Promise<void> {
  let attempts = 0;
  await page.route(urlPattern, async (route: Route) => {
    attempts++;
    if (attempts <= failCount) {
      await route.fulfill({ status: 500, body: 'Server Error' });
    } else {
      const url = route.request().url();
      if (url.includes('/history') || url.includes('/analyses')) {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify(MOCK_HISTORY_ITEMS),
        });
      } else {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify(MOCK_ANALYSIS_RESULT),
        });
      }
    }
  });
}

/**
 * Freeze all CSS animations/transitions for deterministic screenshots.
 */
export async function freezeAnimations(page: Page): Promise<void> {
  await page.addStyleTag({
    content: `*, *::before, *::after {
      animation-duration: 0s !important;
      animation-delay: 0s !important;
      transition-duration: 0s !important;
      transition-delay: 0s !important;
    }`,
  });
}

/**
 * Full chaos test page setup: inject state + freeze animations.
 */
export async function setupChaosPage(page: Page): Promise<void> {
  await injectMockState(page);
  await freezeAnimations(page);
}
