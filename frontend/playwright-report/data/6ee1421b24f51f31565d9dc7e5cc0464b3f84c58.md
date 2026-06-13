# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: perf\performance.spec.js >> performance gate: streaming panel visible < 2 500 ms
- Location: tests\perf\performance.spec.js:52:1

# Error details

```
TimeoutError: page.goto: Timeout 15000ms exceeded.
Call log:
  - navigating to "http://localhost:5173/", waiting until "load"

```

# Test source

```ts
  1   | /**
  2   |  * Shared timing & SSE-control utilities for perf, chaos, and load test suites.
  3   |  */
  4   | 
  5   | import fs from "fs";
  6   | import path from "path";
  7   | 
  8   | // ─── Auth bootstrap (matches full_user_flow pattern) ─────────────────────────
  9   | 
  10  | /** Seed auth token into localStorage and inject auth header on enqueue calls. */
  11  | export async function bootstrapAuth(page, token = process.env.E2E_AUTH_TOKEN || "dummy") {
  12  |   await page.addInitScript((t) => {
  13  |     window.localStorage.setItem("auth_token", t);
  14  |     window.sessionStorage.setItem("auth_token", t);
  15  |     window.__TEST_AUTH_TOKEN__ = t;
  16  |   }, token);
  17  | 
  18  |   await page.route("**/v2/jobs/analyze", async (route) => {
  19  |     const h = { ...route.request().headers() };
  20  |     h["Authorization"] = `Bearer ${token}`;
  21  |     h["X-Loadtest-Bypass"] = "1";
  22  |     await route.continue({ headers: h });
  23  |   });
  24  | }
  25  | 
  26  | // ─── Timing helpers ───────────────────────────────────────────────────────────
  27  | 
  28  | /** Returns { mark, elapsed } — mark() records current Date.now(); elapsed() returns ms since mark. */
  29  | export function makeTimer() {
  30  |   let start = 0;
  31  |   return {
  32  |     mark: () => { start = Date.now(); },
  33  |     elapsed: () => Date.now() - start,
  34  |   };
  35  | }
  36  | 
  37  | /** Write timings object as JSON to tests/.results/timings/<name>.json (CI artifact target). */
  38  | export function saveTimings(name, data) {
  39  |   const dir = path.resolve("tests/.results/timings");
  40  |   fs.mkdirSync(dir, { recursive: true });
  41  |   const file = path.join(dir, `${name}.json`);
  42  |   fs.writeFileSync(file, JSON.stringify({ ...data, _ts: new Date().toISOString() }, null, 2));
  43  |   console.log(`[timing] Saved → ${file}`);
  44  | }
  45  | 
  46  | // ─── Navigation helpers ───────────────────────────────────────────────────────
  47  | 
  48  | /** Go to "/" and wait until the prompt input is visible. */
  49  | export async function gotoHome(page) {
> 50  |   await page.goto("/");
      |              ^ TimeoutError: page.goto: Timeout 15000ms exceeded.
  51  |   await page.waitForSelector(
  52  |     'textarea[placeholder*="Describe the workflow request"]',
  53  |     { timeout: 20_000 }
  54  |   );
  55  | }
  56  | 
  57  | /** Fill prompt + click Generate. Returns timestamp of click. */
  58  | export async function submitPrompt(page, text = "Write a professional email template for enterprise clients") {
  59  |   const input = page.getByPlaceholder(/Describe the workflow request/i);
  60  |   await input.fill(text);
  61  |   const btn = page.getByRole("button", { name: /^Generate$/i });
  62  |   const ts = Date.now();
  63  |   await btn.click();
  64  |   return ts;
  65  | }
  66  | 
  67  | // ─── SSE mock helpers (use with page.route) ───────────────────────────────────
  68  | 
  69  | /**
  70  |  * Intercept the SSE events endpoint and replay a controlled stream.
  71  |  * @param {Page} page
  72  |  * @param {Object} opts
  73  |  * @param {"fast"|"slow"|"drop"|"error"} opts.mode
  74  |  *   fast  — instant analysis + 5 chunks + done
  75  |  *   slow  — 500 ms delay per chunk (10 chunks)
  76  |  *   drop  — 2 chunks then server closes without done event
  77  |  *   error — analysis then SSE error event
  78  |  */
  79  | export async function mockSseStream(page, { mode = "fast", jobId = "mock-job-id" } = {}) {
  80  |   const enc = (obj) => `data: ${JSON.stringify(obj)}\n\n`;
  81  |   const evt = (type, obj) => `event: ${type}\n${enc(obj)}`;
  82  | 
  83  |   const analysisPayload = { analysis: { task_type: "optimization", domain: "general", tone: "professional" } };
  84  | 
  85  |   await page.route(`**/v2/jobs/${jobId}/events`, async (route) => {
  86  |     let body = "";
  87  | 
  88  |     if (mode === "fast") {
  89  |       body =
  90  |         evt("analysis", analysisPayload) +
  91  |         [1, 2, 3, 4, 5].map((i) => evt("chunk", { delta: `word${i} ` })).join("") +
  92  |         evt("done", { best_prompt: "word1 word2 word3 word4 word5", analysis: analysisPayload.analysis });
  93  |     } else if (mode === "slow") {
  94  |       // We can't do real delays in route — inject slow chunks via body concatenation.
  95  |       // In CI tests, use page.waitForTimeout checks. For real delay testing use network throttle.
  96  |       body =
  97  |         evt("analysis", analysisPayload) +
  98  |         Array.from({ length: 10 }, (_, i) => evt("chunk", { delta: `slow${i} ` })).join("") +
  99  |         evt("done", { best_prompt: Array.from({ length: 10 }, (_, i) => `slow${i}`).join(" "), analysis: analysisPayload.analysis });
  100 |     } else if (mode === "drop") {
  101 |       // 2 chunks then stream ends — no done event
  102 |       body =
  103 |         evt("analysis", analysisPayload) +
  104 |         evt("chunk", { delta: "partial1 " }) +
  105 |         evt("chunk", { delta: "partial2 " });
  106 |       // intentionally no done event
  107 |     } else if (mode === "error") {
  108 |       body =
  109 |         evt("analysis", analysisPayload) +
  110 |         evt("error", { message: "Upstream provider unavailable (503)", status: "failed" });
  111 |     }
  112 | 
  113 |     await route.fulfill({
  114 |       status: 200,
  115 |       headers: {
  116 |         "Content-Type": "text/event-stream",
  117 |         "Cache-Control": "no-cache",
  118 |         "Access-Control-Allow-Origin": "*",
  119 |       },
  120 |       body,
  121 |     });
  122 |   });
  123 | }
  124 | 
  125 | /**
  126 |  * Intercept /v2/jobs/analyze and return a mock job acceptance response (or error).
  127 |  */
  128 | export async function mockAnalyzeEndpoint(page, { status = 200, jobId = "mock-job-id", error = null } = {}) {
  129 |   await page.route("**/v2/jobs/analyze", async (route) => {
  130 |     if (error) {
  131 |       await route.fulfill({ status, body: JSON.stringify({ error }), contentType: "application/json" });
  132 |       return;
  133 |     }
  134 |     await route.fulfill({
  135 |       status,
  136 |       contentType: "application/json",
  137 |       body: JSON.stringify({
  138 |         job_id: jobId,
  139 |         status: "queued",
  140 |         result: null,
  141 |       }),
  142 |     });
  143 |   });
  144 | }
  145 | 
```