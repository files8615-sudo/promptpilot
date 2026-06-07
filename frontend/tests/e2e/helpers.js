/**
 * E2E test helpers for consistent stream error detection and other common patterns.
 */

import { expect } from "@playwright/test";

/**
 * Check for streaming ERROR or FAILED state in the UI and throw immediately if detected.
 * Useful for fail-fast behavior instead of waiting for poll timeout.
 *
 * @param {Page} page - Playwright page object
 * @throws {Error} If stream ERROR/FAILED state is detected with root-cause message
 *
 * @example
 * await checkForStreamError(page);  // During poll loop or before assertions
 */
export async function checkForStreamError(page) {
  // Check for ERROR badge state
  const streamErrorBadge = page.getByText(/ERROR\s*·\s*#\d+/i).first();
  const streamErrorMessage = page
    .getByText(/Failed to fetch|Streaming failed|Unable to enqueue job|Network error/i)
    .first();

  if (await streamErrorBadge.isVisible().catch(() => false)) {
    const msg = (await streamErrorMessage.textContent().catch(() => null)) || "Unknown stream error";
    throw new Error(`Streaming entered ERROR state: ${msg}`);
  }

  // Check for "Analysis failed" message (generic failure state)
  const failedMessage = page
    .getByText(/Analysis (failed|error)|Stream.*failed|Unable to complete/i)
    .first();

  if (await failedMessage.isVisible().catch(() => false)) {
    const msg = await failedMessage.textContent().catch(() => null);
    throw new Error(`Analysis failed: ${msg}`);
  }
}

/**
 * Wait for streaming response with automatic ERROR state detection during polling.
 * Replaces manual poll + error check boilerplate.
 *
 * @param {Page} page - Playwright page object
 * @param {Locator} contentLocator - Locator for the text element being streamed (e.g., prompt text)
 * @param {number} minLength - Minimum content length before passing (default: 120 chars)
 * @param {number} timeout - Max wait time in ms (default: 120_000)
 * @returns {Promise<number>} Length of streamed content
 * @throws {Error} If stream ERROR state detected or timeout reached
 *
 * @example
 * const promptPanel = page.locator("section").filter({ hasText: /Live optimized prompt/i }).first();
 * const promptText = promptPanel.locator("pre").first();
 * await waitForStreamingContent(page, promptText, 120);
 */
export async function waitForStreamingContent(
  page,
  contentLocator,
  minLength = 120,
  timeout = 120_000
) {
  let finalLength = 0;
  const pollStartMs = Date.now();

  await expect
    .poll(
      async () => {
        // Fail fast if ERROR state detected
        try {
          await checkForStreamError(page);
        } catch (err) {
          throw err; // Propagate stream errors
        }

        const value = (await contentLocator.textContent()) || "";
        finalLength = value.replace(/\|/g, "").trim().length;
        
        // If we've gotten some content but it's not growing for a while, 
        // check if the stream has failed/paused
        if (finalLength > 0 && Date.now() - pollStartMs > 30_000) {
          await checkForStreamError(page); // Final check after 30s
        }
        
        return finalLength;
      },
      { timeout, interval: 2_000 }  // Increased interval to reduce poll frequency
    )
    .toBeGreaterThan(minLength);

  return finalLength;
}

/**
 * Verify streaming completion state badge is visible.
 * Use after stream content has arrived to confirm final state.
 *
 * @param {Page} page - Playwright page object
 * @param {number} timeout - Max wait time in ms (default: 120_000)
 * @throws {Error} If completion badge not visible or ERROR state detected
 *
 * @example
 * await verifyStreamingCompletion(page);
 */
export async function verifyStreamingCompletion(page, timeout = 120_000) {
  // Final check before asserting completion
  await checkForStreamError(page);
  await expect(page.getByText(/COMPLETED\s*·\s*#\d+/i)).toBeVisible({ timeout });
}
