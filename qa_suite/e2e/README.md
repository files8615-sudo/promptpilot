# End-to-End QA Suite

This suite covers:

- Frontend UI flow (Playwright)
- Backend API modes
- SSE/WebSocket streaming contracts
- LLM pipeline output contracts
- Chrome extension test plan

## Files

- `frontend/tests/e2e/full_user_flow.spec.js`
- `qa_suite/e2e/streaming_e2e_suite.py`
- `extension/tests/EXTENSION_E2E_TEST_PLAN.md`

## Prerequisites

1. Backend running on `http://127.0.0.1:8000`
2. Frontend running on `http://127.0.0.1:5173`
3. Python deps installed from `requirements.txt`
4. Frontend deps installed (`npm install` in `frontend`)

## 1) Run Frontend Playwright Test

From `frontend`:

```powershell
npm install
npx playwright install chromium
$env:E2E_AUTH_TOKEN = "<valid-user-jwt>"
$env:FRONTEND_URL = "http://127.0.0.1:5173"
npm run e2e
```

Expected output (pass signature):

- `1 passed` in Playwright summary
- HTML report generated in `frontend/playwright-report`

## 2) Run API + Streaming + Modes Contract Suite

From repository root:

```powershell
python qa_suite/e2e/streaming_e2e_suite.py `
  --base-url http://127.0.0.1:8000 `
  --ws-url ws://127.0.0.1:8000/ws/inline-optimize `
  --supabase-url https://tacxcngpqwlwncqwyjhh.supabase.co `
  --anon-key "<supabase-anon-key>" `
  --email "loadtest@example.com" `
  --password "LoadTest@123456"
```

Expected output (pass signature):

- `=== E2E STREAM/API SUITE REPORT ===`
- Multiple `[PASS]` lines for:
  - `Default mode endpoint`
  - `Deep reasoning endpoint`
  - `Agent mode endpoint`
  - `Developer mode endpoint`
  - `SSE first event arrival`
  - `WS <mode> chunk ordering`
  - `WS <mode> done metrics`
- `Failed: 0`

Expected output (failure signature):

- `[FAIL] ... processing_started missing`
- `[FAIL] ... chunk seq order broken`
- `[FAIL] ... duplicate event signatures detected`
- Process exit code `1`

## 3) Run Extension Validation

Use manual/assisted execution from:

- `extension/tests/EXTENSION_E2E_TEST_PLAN.md`

Expected output:

- Test evidence for `TC-EXT-001` through `TC-EXT-005`
- Logged event timeline showing `analysis -> chunk* -> done`

## 4) One-Command Orchestrator

From repository root:

```powershell
powershell -ExecutionPolicy Bypass -File .\qa_suite\e2e\run_all_e2e.ps1 `
  -BaseUrl http://127.0.0.1:8000 `
  -WsUrl ws://127.0.0.1:8000/ws/inline-optimize `
  -SupabaseUrl https://tacxcngpqwlwncqwyjhh.supabase.co `
  -AnonKey "<supabase-anon-key>" `
  -Email "loadtest@example.com" `
  -Password "LoadTest@123456"
```

Alternative (if you already have a JWT):

```powershell
powershell -ExecutionPolicy Bypass -File .\qa_suite\e2e\run_all_e2e.ps1 `
  -AuthToken "<user-jwt>" `
  -AnonKey "<supabase-anon-key>" `
  -Email "loadtest@example.com" `
  -Password "LoadTest@123456"
```

Expected orchestrator outputs:

- Logs under `qa_suite/e2e/results/<run_id>/`
- Consolidated summary markdown:
  - `qa_suite/e2e/results/<run_id>/summary.md`
- Process exits `0` only when all selected suites pass

## Recommended Execution Order

1. API/stream suite (fast regression signal)
2. Frontend Playwright flow
3. Extension end-to-end plan
