import { defineConfig, devices } from "@playwright/test";

const baseURL = process.env.FRONTEND_URL || "http://localhost:5173";
const hasAuthToken = Boolean(process.env.E2E_AUTH_TOKEN);

console.log(`[playwright] FRONTEND_URL=${baseURL}`);
console.log(`[playwright] E2E_AUTH_TOKEN present=${hasAuthToken}`);

export default defineConfig({
  testDir: "./tests/e2e",
  timeout: 120_000,
  expect: {
    timeout: 15_000,
  },
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"], ["html", { outputFolder: "playwright-report", open: "never" }]],
  use: {
    baseURL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
});
