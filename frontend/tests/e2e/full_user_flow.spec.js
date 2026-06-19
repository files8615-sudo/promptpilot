import { test, expect } from "@playwright/test";
import { checkForStreamError, waitForStreamingContent, verifyStreamingCompletion } from "./helpers.js";

test.describe("Frontend live user flow", () => {
  test("user input -> API -> streaming -> response render", async ({ page }) => {
    const authToken = process.env.E2E_AUTH_TOKEN;
    if (!authToken) {
      throw new Error("Missing E2E_AUTH_TOKEN. Export token in the same terminal session before running Playwright.");
    }

    await page.addInitScript((token) => {
      window.localStorage.setItem("auth_token", token);
      window.sessionStorage.setItem("auth_token", token);
      // Ensure the token is available globally for debugging
      window.__TEST_AUTH_TOKEN__ = token;
    }, authToken);

    page.on("console", (msg) => console.log(`[browser console] ${msg.type()}: ${msg.text()}`));
    page.on("pageerror", (err) => console.error(`[browser pageerror] ${err.stack || err.message}`));

    // Only intercept the enqueue endpoint to add auth headers, not SSE streams
    await page.route("**/v2/jobs/analyze", async (route) => {
      const headers = route.request().headers();
      headers["Authorization"] = `Bearer ${authToken}`;
      headers["X-Loadtest-Bypass"] = "1";
      await route.continue({ headers });
    });

    await page.goto("/");

    // Verify token is in localStorage
    const tokenInStorage = await page.evaluate(() => localStorage.getItem("auth_token"));
    console.log(`[test] Token in localStorage: ${tokenInStorage ? tokenInStorage.substring(0, 20) + "..." : "MISSING"}`);
    if (!tokenInStorage) {
      throw new Error("Token not found in localStorage after page load");
    }

    const promptInput = page.getByPlaceholder(/Describe the workflow request you want to optimize and prove/i);
    await expect(promptInput).toBeVisible({ timeout: 15000 });
    await promptInput.fill(
      "Design a secure, scalable prompt optimization backend with clear rollout steps and measurable SLOs."
    );

    const generateButton = page.getByRole("button", { name: /^Generate$/i });


    const submitTs = Date.now();
    await generateButton.click();

    // Stream must start quickly in UI state.
    await expect(page.getByText(/(CONNECTING|STREAMING)\s*·\s*#\d+/i)).toBeVisible({ timeout: 2_500 });
    const startLatencyMs = Date.now() - submitTs;
    expect(startLatencyMs).toBeLessThan(2_500);

    const promptPanel = page.locator("section").filter({ hasText: /Live optimized prompt/i }).first();
    await expect(promptPanel).toBeVisible({ timeout: 30_000 });

    const promptText = promptPanel.locator("pre").first();

    // Wait for streaming content with automatic fail-fast on ERROR state.
    await waitForStreamingContent(page, promptText, 50, 30_000);

    // Completion is mandatory: stream must reach terminal COMPLETED state.
    await verifyStreamingCompletion(page, 30_000);

    const contentText = await promptText.textContent().catch(() => "");
    console.log("[test] Stream produced " + contentText.length + " chars of content");
  });
});
