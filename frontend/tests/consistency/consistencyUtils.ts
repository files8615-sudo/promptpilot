/**
 * Consistency test utilities.
 *
 * Covers three axes:
 *  1. Cross-component consistency  — same data value must appear identically
 *                                    across grid rows, ROI card, and any panel
 *  2. Render drift detection        — CSR deferred-value flicker detection
 *                                    (this is a Vite SPA, not SSR; we test
 *                                    client-side hydration drift from async
 *                                    effects and deferred renders instead)
 *  3. Idle-cycle resilience         — idle→interact→idle patterns must not
 *                                    corrupt state or produce stale values
 *
 * All helpers emit [CONSISTENCY] console lines for CI log scanning.
 */
import { type Page, type Locator, expect } from '@playwright/test';
import { MOCK_ANALYSIS_RESULT, MOCK_HISTORY_ITEMS } from '../fixtures/mockData';

// ── Store injection ───────────────────────────────────────────────────────────

/**
 * Seeds all storage layers used by the app:
 *   - localStorage 'app-store' (Zustand persist slice)
 *   - individual secureStorage keys the store reads on init
 *   - feature flag overrides
 *
 * Injects BOTH analysisResult AND historyItems so cross-component
 * tests have data available in every view without API calls.
 */
export async function injectConsistencyStore(
  page: Page,
  overrides: { analysisResult?: object; historyItems?: object[] } = {}
): Promise<void> {
  const result = overrides.analysisResult ?? MOCK_ANALYSIS_RESULT;
  const items  = overrides.historyItems  ?? MOCK_HISTORY_ITEMS;

  await page.addInitScript(
    ({ result: r, items: itms }) => {
      const ffOverrides = {
        DIFF_VIEWER: true,
        DATA_GRID: true,
        WORKER_DIFF: false,
        WORKER_GRID: false,
        LOCAL_FIRST: false,
      };
      localStorage.setItem('__ff_overrides', JSON.stringify(ffOverrides));
      localStorage.setItem('analysisResult', JSON.stringify(r));
      localStorage.setItem('historyItems', JSON.stringify(itms));

      const zustandState = {
        state: {
          analysisResult: r,
          historyItems: itms,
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
      localStorage.setItem('app-store', JSON.stringify(zustandState));
    },
    { result, items }
  );
}

// ── Value extraction ──────────────────────────────────────────────────────────

/**
 * Extracts all `N%` patterns from a text string.
 * Returns the first match, or null if none found.
 */
export function extractPct(text: string | null): string | null {
  if (!text) return null;
  const m = text.match(/(\d+(?:\.\d+)?)%/);
  return m ? m[1] + '%' : null;
}

/**
 * Extracts all `$N.NNNNN` patterns from a text string.
 * Returns the first match, or null if none found.
 */
export function extractCost(text: string | null): string | null {
  if (!text) return null;
  const m = text.match(/\$(\d+\.\d+)/);
  return m ? '$' + m[1] : null;
}

/**
 * Extracts numeric score (e.g. "8.5/10" → "8.5").
 */
export function extractScore(text: string | null): string | null {
  if (!text) return null;
  const m = text.match(/(\d+(?:\.\d+)?)\/10/);
  return m ? m[1] : null;
}

/**
 * Reads text from a locator with a label for logging. Returns '' on failure.
 */
export async function readText(locator: Locator, label: string): Promise<string> {
  try {
    const t = await locator.textContent({ timeout: 5000 }) ?? '';
    console.log(`[CONSISTENCY] "${label}": "${t.trim().slice(0, 80)}"`);
    return t;
  } catch {
    console.log(`[CONSISTENCY] "${label}": NOT VISIBLE`);
    return '';
  }
}

// ── Drift detection ───────────────────────────────────────────────────────────

/**
 * Records N text snapshots at intervalMs gaps.
 * A consistent component will have Set.size === 1.
 */
export async function snapshotPoll(
  locator: Locator,
  count: number,
  intervalMs: number,
  label: string
): Promise<string[]> {
  const snaps: string[] = [];
  for (let i = 0; i < count; i++) {
    snaps.push(await locator.textContent({ timeout: 5000 }) ?? '');
    if (i < count - 1) await locator.page().waitForTimeout(intervalMs);
  }
  const unique = new Set(snaps).size;
  console.log(
    `[CONSISTENCY] Drift poll "${label}" (${count}×${intervalMs}ms): ${unique} unique value(s) — ${unique === 1 ? '✅ STABLE' : '❌ DRIFTED'}`
  );
  return snaps;
}

/**
 * Asserts all snapshots are equal, throwing a structured error on first diff.
 */
export function assertNoDrift(snaps: string[], label: string): void {
  const first = snaps[0];
  snaps.forEach((s, i) => {
    if (s !== first) {
      throw new Error(
        `[CONSISTENCY] DRIFT in "${label}" at snapshot ${i}:\n` +
        `  Expected: "${first.slice(0, 100)}"\n` +
        `  Got:      "${s.slice(0, 100)}"`
      );
    }
  });
}

// ── Idle simulation ───────────────────────────────────────────────────────────

export interface IdleCycle {
  idleMs: number;
  action: (page: Page) => Promise<void>;
  assertion: (page: Page) => Promise<void>;
}

/**
 * Runs a sequence of idle-then-interact cycles.
 * Each cycle: wait idleMs → run action → run assertion.
 * Reports pass/fail per cycle.
 */
export async function runIdleCycles(page: Page, cycles: IdleCycle[]): Promise<void> {
  for (let i = 0; i < cycles.length; i++) {
    const { idleMs, action, assertion } = cycles[i];
    console.log(`[CONSISTENCY] Idle cycle ${i + 1}/${cycles.length}: idle ${idleMs}ms`);
    await page.waitForTimeout(idleMs);
    await action(page);
    await assertion(page);
    console.log(`[CONSISTENCY] Cycle ${i + 1}: ✅ passed`);
  }
}

// ── Row click navigation helper ───────────────────────────────────────────────

/**
 * Clicks history-row-{idx} and waits for the results page to load.
 * Returns the row's text content before clicking (for cross-component comparison).
 */
export async function clickHistoryRowAndNavigate(
  page: Page,
  rowIdx: number,
  timeout: number = 5000
): Promise<string> {
  const row = page.locator(`[data-testid="history-row-${rowIdx}"]`);
  await row.waitFor({ state: 'visible', timeout });
  const rowText = await row.textContent() ?? '';
  console.log(
    `[CONSISTENCY] history-row-${rowIdx} text: "${rowText.trim().slice(0, 80)}"`
  );
  await row.click();
  // Wait for navigation to results
  await page.waitForURL('**/results', { timeout });
  await page.waitForLoadState('domcontentloaded');
  return rowText;
}
