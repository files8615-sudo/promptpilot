# Chrome Extension End-to-End Test Plan

## Scope

Validate full extension flow:

1. Content script captures user text
2. Background script calls backend stream API
3. Stream events are relayed to content UI
4. Optimized response renders and can be applied

## Preconditions

- Extension built: `npm run build:chrome`
- Backend running at configured `VITE_API_BASE_URL`
- Valid auth/session token available in extension context
- Test page available (for example: `https://chatgpt.com`)

## Environment Matrix

1. Chromium stable (latest)
2. Chromium beta (optional)
3. Backend local (`http://127.0.0.1:8000`)
4. Backend compose stack (`docker compose up -d`)

## Test Cases

### TC-EXT-001 Inline Optimize Happy Path

Steps:

1. Select a paragraph (> 40 chars) in editable text area.
2. Click `Optimize with PI`.
3. Wait for inline panel stream to begin.
4. Verify output text appears progressively.
5. Click `Copy` and validate clipboard content not empty.

Assertions:

- Stream receives `analysis`, `chunk`, `done`.
- No `error` event emitted.
- Final optimized text length > original text length * 0.3.

### TC-EXT-002 Mode Switching Coverage

Steps:

1. Open suggestion box and cycle modes: `AUTO`, `FAST`, `PRO`, `ARCHITECT`.
2. Trigger optimize in each mode.

Assertions:

- Outbound payload `target_mode` matches selected mode.
- Stream completes in all modes.
- Mode badge updates in UI.

### TC-EXT-003 Missing Event Detection

Steps:

1. Intercept backend response and drop `done` event.
2. Trigger optimize.

Assertions:

- UI enters degraded/error state within timeout.
- User sees actionable retry message.

### TC-EXT-004 Duplicate Event Detection

Steps:

1. Replay a `chunk` event twice (same `event_id` / payload).
2. Trigger optimize.

Assertions:

- Duplicate chunk is ignored.
- Rendered text does not double-append duplicate delta.

### TC-EXT-005 Broken Stream Recovery

Steps:

1. Terminate socket mid-stream.
2. Observe retry/fallback behavior.

Assertions:

- Extension surfaces recoverable error message.
- Fallback API path runs if enabled.
- UI does not freeze.

### TC-EXT-006 Security Guardrails

Steps:

1. Run extension on disallowed host.
2. Trigger optimize.

Assertions:

- No privileged action occurs.
- Disabled-site UX is visible.

## Instrumentation Checklist

1. Capture `chrome.runtime.onMessage` payloads for `v2.analyze.event`.
2. Log event sequence (`event_id`, `type`, `delta_len`).
3. Save HAR/network logs for backend stream calls.
4. Preserve console logs from content + background contexts.

## Pass/Fail Criteria

- Pass: All mandatory cases (`TC-EXT-001` to `TC-EXT-005`) succeed with no critical defects.
- Fail: Any missing terminal event (`done/error`), duplicate render bug, or broken recovery path.

## Defect Severity Guide

1. Critical: data corruption, duplicated final output, auth bypass.
2. High: stream hangs with no completion signal.
3. Medium: mode mismatch between UI and request payload.
4. Low: cosmetic status indicator issues.
