#!/usr/bin/env bash
# Developer Quick Reference - Ordered SSE Streaming System

## ============================================================================
## BUILD & VALIDATION
## ============================================================================

# Frontend build
cd frontend && npm run build
# Expected: ✓ built in ~15s, no errors, dist/ created

# Extension build  
cd extension && npm run build:chrome
# Expected: ✓ built in ~5s, dist-chrome/ with manifest.json

# Check for errors (all should be zero)
npm run build 2>&1 | grep -i error || echo "✓ No build errors"

# Verify dependencies installed
npm list @tanstack/react-query zustand
# Expected: both packages listed

## ============================================================================
## LOCAL TESTING
## ============================================================================

# 1. Load extension in Chrome
#    - Open chrome://extensions
#    - Enable "Developer mode" (toggle top-right)
#    - Click "Load unpacked"
#    - Select: Agent_Promte/extension/dist-chrome/

# 2. Monitor background worker logs
#    - Right-click extension icon → "Inspect background page"
#    - Console tab shows [SSE] Event #0, #1, #2, ... logs
#    - Network tab shows GET /v2/jobs/{jobId}/events with Last-Event-ID header

# 3. Monitor content script logs
#    - On ChatGPT/Claude page, open page DevTools (F12)
#    - Console tab shows event ID deduplication logs
#    - Look for: "lastStreamEventId: X, incoming eventId: Y"

# 4. Trigger optimize flow
#    - On ChatGPT/Claude, select prompt text (5+ words)
#    - Press Ctrl+Shift+O OR trigger auto-suggest
#    - Popup opens → Start button visible → Click to analyze

# 5. Verify stream ordering
#    - Background console should show:
#      [SSE] Event #0: analysis
#      [SSE] Event #1: chunk
#      [SSE] Event #2: chunk
#      [SSE] Event #3: chunk
#      [SSE] Event #4: done
#    - Event IDs should be strictly increasing (no gaps)

## ============================================================================
## DEBUGGING COMMANDS
## ============================================================================

# Check background worker for streaming errors
# (in background DevTools console)
console.log = (msg) => console.warn("[LOG]", msg);  // Redirect console
// Search for "[SSE]" to filter stream logs

# Verify Last-Event-ID header on reconnect
# (in Network tab of background DevTools)
// Look for GET request to /v2/jobs/{jobId}/events
// Check Headers → Request Headers → Last-Event-ID: <number>

# Simulate network failure to test reconnect
# (in DevTools Network tab)
// Method 1: Throttle to offline mid-stream
//   Click throttle icon → select "Offline"
// Method 2: Unplug network cable
// Method 3: Pause background worker script (add breakpoint)

# Check React Query cache status
# (in browser DevTools console on frontend)
window.__REACT_QUERY_DEVTOOLS_PANEL__ // if dev tools installed
// Or inspect Network tab for 304 Not Modified responses

# Verify Zustand store state
# (in browser DevTools console on frontend)
import { useStreamingStore } from './frontend/src/store/streamingStore.js'
const store = useStreamingStore.getState()
console.log('Current store state:', store)

## ============================================================================
## PERFORMANCE MONITORING
## ============================================================================

# Measure stream latency (time from click to first chunk)
# (in background console during stream)
const startTime = Date.now()
// ... stream receives first chunk ...
console.log('Time to first chunk:', Date.now() - startTime, 'ms')
// Expected: 500-2000ms (depending on backend processing)

# Count events processed per second
# (analyze [SSE] Event logs in background console)
// Manual: Count events in N seconds
// Expected: 5-20 events/sec (depends on backend analysis complexity)

# Check reconnect backoff sequence
# (in background console, trigger network failure)
[SSE] Reconnect attempt 1/10, backoff 300ms
[SSE] Reconnect attempt 2/10, backoff 600ms
[SSE] Reconnect attempt 3/10, backoff 1200ms
[SSE] Reconnect attempt 4/10, backoff 2400ms
[SSE] Reconnect attempt 5/10, backoff 5000ms
[SSE] Reconnect attempt 6/10, backoff 5000ms (capped)
# Expected: exponential growth 300 → 5000 (capped)

## ============================================================================
## COMMON ISSUES & FIXES
## ============================================================================

# Issue: Extension not loading (manifest error)
# Fix:
#   - Verify dist-chrome/manifest.json exists
#   - Check manifest version is "3"
#   - Run: npm run build:chrome (rebuild)

# Issue: Stream events not arriving
# Fix:
#   - Verify backend API running: curl http://127.0.0.1:8000/health
#   - Check API_BASE_URL in background.js (should be http://127.0.0.1:8000)
#   - Verify /v2/jobs/analyze endpoint exists
#   - Check backend logs for errors

# Issue: Duplicate chunks in UI
# Fix:
#   - Check content script console for event ID deduplication logs
#   - Verify lastStreamEventId is incrementing (should not reset mid-stream)
#   - Clear browser cache (might have stale response)

# Issue: Diff preview not rendering
# Fix:
#   - Check promptDiff.js logic: diffPrompts(original, optimized)
#   - Verify both strings are non-empty before calling diff
#   - Check browser console for tokenization errors
#   - Ensure buildDiffMarkup is called with correct parameters

# Issue: Reconnect not working
# Fix:
#   - Verify Last-Event-ID header being sent (check Network tab)
#   - Check backend returns event with matching ID
#   - Verify gap detection logic: if (nextId > lastEventId + 1)
#   - Monitor exponential backoff sequence (should not be constant)

# Issue: React Query cache not working
# Fix:
#   - Check QueryClientProvider is wrapping App in main.jsx
#   - Verify staleTime config (should be 10000ms)
#   - Clear browser cache: DevTools → Storage → Clear site data
#   - Check Network tab for 304 Not Modified responses

## ============================================================================
## USEFUL CONSOLE SNIPPETS
## ============================================================================

# Get all [SSE] logs from background worker (paste in background console)
(() => {
  const logs = [];
  const originalLog = console.log;
  console.log = (...args) => {
    const msg = args.join(' ');
    if (msg.includes('[SSE]')) logs.push(msg);
    originalLog(...args);
  };
  setTimeout(() => console.table(logs), 5000);
})()

# Extract event sequence from logs
logs.map(msg => msg.match(/Event #(\d+)/)?.[1]).filter(Boolean)
// Expected: ['0', '1', '2', '3', '4']

# Calculate gap locations
const eventIds = [0, 1, 2, 5, 6, 7];  // Example with gap at 3-4
const gaps = [];
for (let i = 0; i < eventIds.length - 1; i++) {
  if (eventIds[i+1] - eventIds[i] > 1) {
    gaps.push(`Gap between ${eventIds[i]} and ${eventIds[i+1]}`);
  }
}
console.log(gaps);  // ['Gap between 2 and 5']

## ============================================================================
## DEPLOYMENT CHECKLIST
## ============================================================================

Before pushing to production:

- [ ] All tests passing (E2E: stream ordering, diff rendering, reconnect)
- [ ] No errors in frontend build: npm run build (from frontend/)
- [ ] No errors in extension build: npm run build:chrome (from extension/)
- [ ] Backend /v2/jobs/{job_id}/events endpoint returning proper SSE
- [ ] Backend /v2/jobs/analyze endpoint returning jobId correctly
- [ ] Last-Event-ID header properly parsed by backend
- [ ] Event IDs strictly increasing (no duplicates on backend)
- [ ] Gap recovery tested (simulate mid-stream disconnect, verify resume)
- [ ] Extension manifest.json version is "3"
- [ ] No console errors or warnings (check all three contexts)
- [ ] React Query not causing stale data issues (clear cache before testing)
- [ ] Zustand store persisting state correctly (verify in Redux DevTools if installed)
- [ ] Performance acceptable on slower networks (check Chrome DevTools throttling)

## ============================================================================
## GIT COMMIT REFERENCE
## ============================================================================

Key files created/modified this session:

Created:
  frontend/src/lib/sseClient.js
  frontend/src/lib/promptDiff.js
  frontend/src/store/streamingStore.js
  frontend/src/hooks/useAnalyzeJob.js
  frontend/src/components/streaming/*.jsx (5 files)
  extension/public/background.js (rewritten)
  BUILD_STATUS.md (this directory)

Modified:
  frontend/package.json (+dependencies)
  frontend/src/main.jsx (added QueryClientProvider)
  frontend/src/App.jsx (added StreamingContainer)
  frontend/src/index.css (added gradient)
  extension/src/content/api.js (event deduplication)
  extension/src/content/ui.js (diff rendering)
  extension/src/content/index.js (stream reset)
  extension/src/content/observers.js (smart trigger)
  extension/src/content/state.js (lastStreamEventId field)

Suggested commit message:
  "feat: implement ordered SSE streaming with replay safety
  
  - Add RFC6202-compliant SSE parser with Last-Event-ID support
  - Implement gap detection + mismatch recovery in hooks
  - Add Zustand store for streaming UI state
  - Create 5 streaming panels (Analysis, Diff, Builder, Variants, Scores)
  - Rewrite extension background worker for ordered events
  - Add event ID deduplication in content scripts
  - Implement LCS-based diff preview with editable textarea
  - Add smart trigger heuristic for suggestion box
  - Integrate React Query for server state caching
  
  Fixes: [Issue number if applicable]
  "

## ============================================================================
## SUPPORT CONTACTS
## ============================================================================

For questions about:
- SSE protocol: See RFC 6202 (event-stream spec)
- Zustand: https://zustand-demo.vercel.app
- React Query: https://tanstack.com/query/latest
- Chrome background workers: https://developer.chrome.com/docs/extensions/mv3/background_pages
- Content scripts: https://developer.chrome.com/docs/extensions/mv3/content_scripts

## ============================================================================

End of quick reference guide
Generated: Build validation phase (post-implementation)
Status: Ready for manual E2E testing and UAT deployment
