/**
 * Stability test utilities.
 *
 * Covers three axes:
 *  1. Value stability   — DOM content must not change after initial render
 *  2. Navigation safety — route interruptions must not corrupt store state
 *  3. Lifecycle recovery— visibility/focus events must not break the UI
 *
 * All helpers emit structured [STABILITY] console lines for CI log scanning.
 */
import { type Page, type Locator, expect } from '@playwright/test';
import { MOCK_ANALYSIS_RESULT, MOCK_HISTORY_ITEMS } from '../fixtures/mockData';

// ── Store injection ───────────────────────────────────────────────────────────

/**
 * Injects analysis result + history into the Zustand store via the same
 * secureStorage keys the app reads on boot.
 * Must be called inside page.addInitScript to run before React hydrates.
 */
export async function injectFullStore(page: Page): Promise<void> {
  await page.addInitScript(
    ({ result, items, ffOverrides }) => {
      // Feature flags
      localStorage.setItem('__ff_overrides', JSON.stringify(ffOverrides));

      // secureStorage uses plain localStorage under the hood in browser env
      localStorage.setItem('analysisResult', JSON.stringify(result));
      localStorage.setItem('historyItems', JSON.stringify(items));

      // Zustand persist slice key (Zustand persist middleware uses this)
      const zustandState = {
        state: {
          analysisResult: result,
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
      localStorage.setItem('app-store', JSON.stringify(zustandState));
    },
    {
      result: MOCK_ANALYSIS_RESULT,
      items: MOCK_HISTORY_ITEMS,
      ffOverrides: {
        DIFF_VIEWER: true,
        DATA_GRID: true,
        WORKER_DIFF: false,
        WORKER_GRID: false,
        LOCAL_FIRST: false,
      },
    }
  );
}

// ── Value Stability Helpers ───────────────────────────────────────────────────

export interface StabilitySnapshot {
  index: number;
  text: string;
  timestampMs: number;
}

/**
 * Polls a locator's text content N times with intervalMs gaps.
 * Returns all snapshots for comparison.
 * A stable element will have identical text in every snapshot.
 */
export async function pollTextContent(
  locator: Locator,
  count: number,
  intervalMs: number
): Promise<StabilitySnapshot[]> {
  const snapshots: StabilitySnapshot[] = [];

  for (let i = 0; i < count; i++) {
    const text = await locator.textContent() ?? '';
    snapshots.push({ index: i, text, timestampMs: Date.now() });
    if (i < count - 1) {
      await locator.page().waitForTimeout(intervalMs);
    }
  }

  const uniqueValues = new Set(snapshots.map((s) => s.text));
  const stable = uniqueValues.size === 1;

  console.log(
    `[STABILITY] Poll(${count}×${intervalMs}ms) — unique values: ${uniqueValues.size} — ${stable ? '✅ STABLE' : '❌ FLICKERED'}`
  );

  return snapshots;
}

/**
 * Asserts all snapshots contain identical text.
 * Fails with a readable diff showing which snapshot changed.
 */
export function assertAllSnapshotsEqual(snapshots: StabilitySnapshot[]): void {
  const first = snapshots[0].text;
  for (const snap of snapshots) {
    if (snap.text !== first) {
      throw new Error(
        `[STABILITY] FLICKER at snapshot #${snap.index}:\n` +
        `  Expected: "${first.slice(0, 120)}"\n` +
        `  Got:      "${snap.text.slice(0, 120)}"`
      );
    }
  }
}

// ── Mutation Observer Helper ─────────────────────────────────────────────────

/**
 * Attaches a MutationObserver to the given selector.
 * Returns count of DOM mutations observed during the observation window.
 */
export async function countDOMMutations(
  page: Page,
  selector: string,
  observeMs: number
): Promise<number> {
  const mutationCount = await page.evaluate(
    async ({ sel, ms }) => {
      const el = document.querySelector(sel);
      if (!el) return -1;

      let count = 0;
      const observer = new MutationObserver(() => { count++; });
      observer.observe(el, { childList: true, subtree: true, characterData: true });

      await new Promise((r) => setTimeout(r, ms));
      observer.disconnect();
      return count;
    },
    { sel: selector, ms: observeMs }
  );

  console.log(
    `[STABILITY] MutationObserver on "${selector}" (${observeMs}ms): ${mutationCount} mutations`
  );

  return mutationCount;
}

// ── Interruption Helpers ─────────────────────────────────────────────────────

/**
 * Performs N rapid route interruptions (navigate away + back) and returns
 * whether the target selector is visible after each cycle.
 */
export async function rapidRouteInterrupt(
  page: Page,
  targetRoute: string,
  interruptRoute: string,
  cycles: number,
  targetSelector: string
): Promise<{ cyclesPassed: number; totalCycles: number }> {
  let passed = 0;

  for (let i = 0; i < cycles; i++) {
    await page.goto(interruptRoute);
    await page.waitForLoadState('domcontentloaded');
    await page.goto(targetRoute);
    await page.waitForLoadState('domcontentloaded');

    // Give React a moment to hydrate
    await page.waitForTimeout(300);

    const target = page.locator(targetSelector);
    const visible = await target.isVisible({ timeout: 3000 });
    if (visible) passed++;

    console.log(
      `[STABILITY] Interrupt cycle ${i + 1}/${cycles}: ${visible ? '✅' : '❌'} ${targetSelector}`
    );
  }

  return { cyclesPassed: passed, totalCycles: cycles };
}

// ── Lifecycle Event Helpers ───────────────────────────────────────────────────

/**
 * Simulates a tab going to background and returning.
 * Fires both visibilitychange and focus/blur events.
 */
export async function simulateTabBackground(page: Page, backgroundMs: number): Promise<void> {
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', {
      value: 'hidden',
      writable: true,
      configurable: true,
    });
    Object.defineProperty(document, 'hidden', {
      value: true,
      writable: true,
      configurable: true,
    });
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('blur'));
  });

  console.log(`[STABILITY] Tab backgrounded — waiting ${backgroundMs}ms`);
  await page.waitForTimeout(backgroundMs);

  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', {
      value: 'visible',
      writable: true,
      configurable: true,
    });
    Object.defineProperty(document, 'hidden', {
      value: false,
      writable: true,
      configurable: true,
    });
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('focus'));
  });

  await page.bringToFront();
  console.log(`[STABILITY] Tab foregrounded`);
}

/**
 * Reads a text snapshot from a locator, optionally waiting for it to be non-empty.
 */
export async function captureTextSnapshot(
  locator: Locator,
  label: string
): Promise<string> {
  const text = await locator.textContent() ?? '';
  console.log(`[STABILITY] Snapshot "${label}": "${text.slice(0, 80).trim()}"`);
  return text;
}
