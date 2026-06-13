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

# Page snapshot

```yaml
- generic [ref=e2]:
  - generic [ref=e5]:
    - banner [ref=e6]:
      - generic [ref=e7]:
        - generic [ref=e9]:
          - generic [ref=e10]: Prompt Intelligence
          - generic [ref=e11]: /
          - generic [ref=e12]: AI Co-Pilot
        - generic [ref=e13]:
          - generic [ref=e14] [cursor=pointer]:
            - img [ref=e15]
            - generic [ref=e17]: K
          - button "Toggle theme" [ref=e18] [cursor=pointer]:
            - img [ref=e20]
          - generic [ref=e22]:
            - generic [ref=e23]: G
            - generic [ref=e24]: Guest
          - button "Sign in" [ref=e25] [cursor=pointer]:
            - img [ref=e26]
            - text: Sign in
    - main [ref=e28]:
      - generic [ref=e30]:
        - generic [ref=e31]:
          - generic [ref=e32]: AI Optimization Engine · Enterprise
          - heading "Prove AI workflows earn their budget." [level=1] [ref=e36]
          - paragraph [ref=e37]: Optimize any prompt. Get before/after cost, quality, and latency proof in seconds.
        - generic [ref=e38]:
          - button "Support" [ref=e39] [cursor=pointer]:
            - img [ref=e40]
            - text: Support
          - button "Documents" [ref=e45] [cursor=pointer]:
            - img [ref=e46]
            - text: Documents
          - button "Compliance" [ref=e49] [cursor=pointer]:
            - img [ref=e50]
            - text: Compliance
          - button "Sales" [ref=e53] [cursor=pointer]:
            - img [ref=e54]
            - text: Sales
          - generic [ref=e56]:
            - generic [ref=e57]:
              - paragraph [ref=e58]: cost
              - paragraph [ref=e59]: −38%
            - generic [ref=e60]:
              - paragraph [ref=e61]: quality
              - paragraph [ref=e62]: 94%
            - generic [ref=e63]:
              - paragraph [ref=e64]: latency
              - paragraph [ref=e65]: −210ms
        - generic [ref=e66]:
          - textbox "Describe the workflow, or paste the prompt you want to optimize…" [active] [ref=e68]
          - generic [ref=e71]:
            - generic [ref=e72]:
              - generic [ref=e73]:
                - img [ref=e74]
                - generic [ref=e77]: Tokens
              - paragraph [ref=e78]: —
              - paragraph [ref=e79]: estimated
            - generic [ref=e80]:
              - generic [ref=e81]:
                - img [ref=e82]
                - generic [ref=e84]: Est. Cost
              - paragraph [ref=e85]: —
              - paragraph [ref=e86]: "per 1k calls: —"
            - generic [ref=e87]:
              - generic [ref=e88]:
                - img [ref=e89]
                - generic [ref=e92]: Latency
              - paragraph [ref=e93]: —
              - paragraph [ref=e94]: time to first token
            - generic [ref=e95]:
              - generic [ref=e96]:
                - img [ref=e97]
                - generic [ref=e99]: Confidence
              - paragraph [ref=e100]: Start typing
          - generic [ref=e101]:
            - generic [ref=e102]:
              - paragraph [ref=e103]: Profile
              - paragraph [ref=e104]: Support Automation
            - generic [ref=e105] [cursor=pointer]:
              - generic [ref=e106]:
                - paragraph [ref=e107]: Shadow ROI
                - paragraph [ref=e108]: Disabled
              - checkbox "Shadow ROI Disabled" [ref=e110]
            - generic [ref=e112]:
              - paragraph [ref=e113]: Session Runs
              - paragraph [ref=e114]: 0 total
          - generic [ref=e115]:
            - generic [ref=e116]:
              - generic [ref=e117]: ↵
              - generic [ref=e118]: to analyze
            - generic [ref=e119]:
              - button "Context" [ref=e120] [cursor=pointer]:
                - text: Context
                - img [ref=e122]
              - button "Analyze" [disabled]:
                - img
                - text: Analyze
        - generic [ref=e124]:
          - button "Write a LinkedIn thought leadership post" [ref=e125] [cursor=pointer]:
            - img [ref=e126]
            - text: Write a LinkedIn thought leadership post
          - button "Generate a FastAPI route with JWT auth" [ref=e129] [cursor=pointer]:
            - img [ref=e130]
            - text: Generate a FastAPI route with JWT auth
          - button "Write an enterprise sales outreach email" [ref=e133] [cursor=pointer]:
            - img [ref=e134]
            - text: Write an enterprise sales outreach email
  - dialog "Cookie consent" [ref=e137]:
    - generic [ref=e139]:
      - generic [ref=e140]:
        - paragraph [ref=e141]: 🍪 We use cookies
        - paragraph [ref=e142]:
          - text: We use strictly necessary cookies to keep you logged in, and optional cookies for preferences and analytics. See our
          - link "Cookie Policy" [ref=e143] [cursor=pointer]:
            - /url: /cookies
          - text: and
          - link "Privacy Policy" [ref=e144] [cursor=pointer]:
            - /url: /privacy
          - text: .
      - generic [ref=e145]:
        - button "Manage" [ref=e146] [cursor=pointer]
        - button "Reject Non-Essential" [ref=e147] [cursor=pointer]
        - button "Accept All" [ref=e148] [cursor=pointer]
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