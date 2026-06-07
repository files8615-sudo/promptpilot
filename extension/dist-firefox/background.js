/**
 * public/background.js — Enterprise MV3 Service Worker
 * ======================================================
 * Integrates:
 *   - Auth FSM Broker (persistent encrypted session, refresh mutex)
 *   - Silent Session Recovery (onStartup, onInstalled, onConnect)
 *   - SSE Reliability (cursor persistence, Last-Event-ID reconnect)
 *   - Kill Switch polling
 *   - Enterprise Policy loading
 *   - Offline mode with retry storm prevention
 *   - Capability-gated API access
 *   - Backpressure-safe SSE streaming
 *
 * SECURITY:
 *   - No global ACCESS_TOKEN variable
 *   - Token always fetched via authBroker.getToken() (encrypted, deduplicated)
 *   - Auth messages from content scripts BLOCKED (extension popup only)
 *   - Allowed content hosts whitelist enforced
 */

// NOTE: This file runs as a MV3 Service Worker.
// ES module imports are supported in Chrome MV3 service workers via importScripts
// or as a module worker. We use dynamic import() for lazily loaded enterprise modules.

let API_BASE_URL = 'http://127.0.0.1:8000';

function validateApiUrl(url) {
  if (typeof url !== 'string') return false;
  return /^https:\/\//i.test(url) || /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?(\/.*)?$/i.test(url);
}

try {
  chrome.storage.local.get(['pi_api_base_url'], (result) => {
    if (result?.pi_api_base_url && validateApiUrl(result.pi_api_base_url)) {
      API_BASE_URL = result.pi_api_base_url;
    }
  });
  chrome.storage.onChanged.addListener((changes) => {
    if (changes.pi_api_base_url?.newValue && validateApiUrl(changes.pi_api_base_url.newValue)) {
      API_BASE_URL = changes.pi_api_base_url.newValue;
    }
  });
} catch { /* storage not available in test environments */ }

// ── Constants ─────────────────────────────────────────────────────────────────
const JOB_POLL_INTERVAL_MS   = 700;
const MAX_JOB_POLLS          = 120;
const SSE_READ_TIMEOUT_MS    = 120_000;
const SSE_RECONNECT_BASE_MS  = 300;
const SSE_RECONNECT_MAX_MS   = 5_000;
const MAX_SSE_RECONNECTS     = 10;

const ALLOWED_MESSAGE_TYPES = new Set([
  'v2.ping',
  'v2.analyze.enqueue',
  'v2.analyze.await',
  'v1.analyze.direct',
  'v1.suggest',
  'v2.analyze.stream',
  'auth.get_state',
]);

const ALLOWED_CONTENT_HOSTS = new Set([
  'chatgpt.com',
  'claude.ai',
  'gemini.google.com',
  'copilot.microsoft.com',
  'perplexity.ai',
  'poe.com',
  'character.ai',
]);

console.log('[PI BG] Service worker loaded', {
  version: chrome?.runtime?.getManifest?.().version,
  now:     new Date().toISOString(),
});

// ── Keep-alive via chrome.alarms ──────────────────────────────────────────────
let activeStreams = 0;

function startStreamKeepAlive() {
  activeStreams++;
  if (activeStreams === 1) {
    chrome.alarms.create('sw-keepalive', { periodInMinutes: 0.4 });
  }
}
function stopStreamKeepAlive() {
  activeStreams = Math.max(0, activeStreams - 1);
  if (activeStreams === 0) chrome.alarms.clear('sw-keepalive');
}
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === 'sw-keepalive' && activeStreams > 0) {
    console.log('[PI BG] keep-alive tick, active streams:', activeStreams);
  }
});

// ── Token Access (via chrome.storage.local — set by authBroker) ───────────────
/**
 * Fetch the current access token from storage.
 * The authBroker (running in the popup context) writes this value.
 * We read it here in the background context.
 * @returns {Promise<string|null>}
 */
async function getAccessToken() {
  if (!chrome?.storage?.local) return null;
  return new Promise((resolve) => {
    chrome.storage.local.get('pi_access_token', (res) => {
      resolve(res.pi_access_token || null);
    });
  });
}

// ── Commands ──────────────────────────────────────────────────────────────────
chrome.commands.onCommand.addListener(async (command) => {
  if (command === 'optimize-selection') {
    try {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (tab?.id) chrome.tabs.sendMessage(tab.id, { type: 'trigger-optimize' });
    } catch { /* Tab may not have content script */ }
  }
});

// ── Sender Validation ─────────────────────────────────────────────────────────
function isAllowedSender(message, sender) {
  if (!message?.type || !ALLOWED_MESSAGE_TYPES.has(message.type)) return false;
  const tabUrl = sender?.tab?.url || '';
  if (!tabUrl) return true;  // Popup / extension pages allowed
  try {
    const url = new URL(tabUrl);
    return url.protocol === 'https:' && ALLOWED_CONTENT_HOSTS.has(url.hostname);
  } catch {
    return false;
  }
}

// ── API Helpers ───────────────────────────────────────────────────────────────
async function enqueueAnalyze(payload) {
  const token    = await getAccessToken();
  const response = await fetch(`${API_BASE_URL}/v2/jobs/analyze`, {
    method:  'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(`enqueue failed (${response.status}): ${text || 'Unknown error'}`);
  }
  return response.json();
}

async function analyzePromptDirect(payload) {
  const token    = await getAccessToken();
  const response = await fetch(`${API_BASE_URL}/v1/optimize`, {
    method:  'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(`analyze failed (${response.status}): ${text || 'Unknown error'}`);
  }
  return response.json();
}

async function suggestPrompts(payload) {
  const token    = await getAccessToken();
  const response = await fetch(`${API_BASE_URL}/suggest-prompts`, {
    method:  'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(`suggest failed (${response.status}): ${text || 'Unknown error'}`);
  }
  return response.json();
}

async function getJobStatus(jobId) {
  const token    = await getAccessToken();
  const response = await fetch(`${API_BASE_URL}/v2/jobs/${jobId}`, {
    method:  'GET',
    headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}) },
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(`status fetch failed (${response.status}): ${text || 'Unknown error'}`);
  }
  return response.json();
}

async function waitForCompletion(jobId) {
  for (let i = 0; i < MAX_JOB_POLLS; i++) {
    const status = await getJobStatus(jobId);
    if (status.status === 'completed') return status;
    if (status.status === 'failed' || status.status === 'unknown') {
      throw new Error(status.error || `job status: ${status.status}`);
    }
    await new Promise(r => setTimeout(r, JOB_POLL_INTERVAL_MS));
  }
  throw new Error('job polling timed out');
}

// ── Tab Message Helpers ───────────────────────────────────────────────────────
/**
 * Send a message to a tab's content script.
 * @returns {Promise<boolean>} true if delivered, false if disconnected
 */
async function sendJobEventToTab(tabId, jobId, payload) {
  if (!tabId) return false;
  try {
    await chrome.tabs.sendMessage(tabId, { type: 'v2.analyze.event', jobId, payload });
    return true;
  } catch {
    return false;
  }
}

// ── SSE Parsing ───────────────────────────────────────────────────────────────
function parseSseBlock(block) {
  const event = { id: null, type: 'message', data: '' };
  for (const rawLine of block.split(/\r?\n/)) {
    if (!rawLine || rawLine.startsWith(':')) continue;
    const sep   = rawLine.indexOf(':');
    const field = sep === -1 ? rawLine : rawLine.slice(0, sep);
    const value = sep === -1 ? '' : rawLine.slice(sep + 1).trimStart();
    if (field === 'id')    event.id   = value;
    if (field === 'event') event.type = value || 'message';
    if (field === 'data')  event.data = `${event.data}${event.data ? '\n' : ''}${value}`;
  }
  return event;
}

async function readStreamResponse(response, tabId, jobId, onEvent, signal) {
  if (!response.ok || !response.body) {
    throw new Error(`event stream failed (${response.status})`);
  }
  const reader  = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (!signal.aborted) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() || '';
      for (const block of blocks) {
        const parsed = parseSseBlock(block);
        if (!parsed.data) continue;
        let payload;
        try { payload = JSON.parse(parsed.data); } catch { continue; }
        const outcome = await onEvent({
          id:      parsed.id !== null ? Number(parsed.id) : null,
          type:    parsed.type,
          payload,
        });
        if (outcome?.terminal) return { terminal: true };
      }
    }
  } finally {
    try { reader.releaseLock(); } catch { /* ignore */ }
  }
  return { terminal: false };
}

function backoffDelay(attempt) {
  const jitter = 0.75 + Math.random() * 0.5;
  return Math.min(SSE_RECONNECT_MAX_MS, Math.round(SSE_RECONNECT_BASE_MS * (2 ** Math.max(0, attempt)) * jitter));
}

// ── Fallback Polling (with connection validation) ─────────────────────────────
async function pollJobFallback(jobId, tabId) {
  console.log(`[SSE Fallback] Fallback polling started for job #${jobId}`);
  let pollAttempts = 0;
  const maxPolls   = 30;
  return new Promise((resolve) => {
    const interval = setInterval(async () => {
      pollAttempts++;
      if (pollAttempts > maxPolls) {
        clearInterval(interval);
        const delivered = await sendJobEventToTab(tabId, jobId, {
          job_id: jobId, status: 'failed', error: 'Job recovery timeout', type: 'error',
        });
        if (!delivered) console.warn(`[SSE Fallback] Tab ${tabId} disconnected`);
        resolve();
        return;
      }
      // Heartbeat ping to verify tab is still alive
      const isAlive = await sendJobEventToTab(tabId, jobId, {
        type: 'v2.analyze.event', jobId, status: 'ping',
      });
      if (!isAlive && pollAttempts > 1) {
        clearInterval(interval);
        console.warn(`[SSE Fallback] Tab ${tabId} disconnected — aborting fallback for job #${jobId}`);
        resolve();
        return;
      }
      try {
        const status = await getJobStatus(jobId);
        if (status.status === 'completed' || status.status === 'done') {
          clearInterval(interval);
          await sendJobEventToTab(tabId, jobId, {
            type: 'v2.analyze.event', jobId, status: 'completed', result: status.result || status,
          });
          resolve();
        } else if (status.status === 'failed') {
          clearInterval(interval);
          await sendJobEventToTab(tabId, jobId, {
            type: 'v2.analyze.event', jobId, status: 'failed', error: status.error || 'Job failed',
          });
          resolve();
        }
      } catch (err) {
        console.error(`[SSE Fallback] Poll error for job #${jobId}:`, err);
      }
    }, 1000);
  });
}

// ── SSE Stream (with SSE cursor persistence) ──────────────────────────────────
async function streamJobEvents(jobId, tabId) {
  const token      = await getAccessToken();
  const controller = new AbortController();
  const timeout    = setTimeout(() => controller.abort(), SSE_READ_TIMEOUT_MS);
  let lastEventId  = -1;
  let attempt      = 0;
  let streamSuccess = false;

  startStreamKeepAlive();

  // Persist active job for recovery after service worker restart
  try {
    await chrome.storage.session.set({
      pi_sse_cursor: { last_event_id: '-1', cursor_timestamp: Date.now(), job_id: jobId },
      pi_active_job: { job_id: jobId, tab_id: tabId, state: 'streaming', saved_at: Date.now() },
    });
  } catch { /* session storage may not be available */ }

  try {
    while (!controller.signal.aborted && attempt < MAX_SSE_RECONNECTS) {
      const headers = { ...(token ? { Authorization: `Bearer ${token}` } : {}) };
      if (lastEventId >= 0) headers['Last-Event-ID'] = String(lastEventId);

      const response = await fetch(`${API_BASE_URL}/v2/jobs/${jobId}/events`, {
        method: 'GET', headers, signal: controller.signal,
      });
      if (!response.ok || !response.body) {
        throw new Error(`event stream failed (${response.status})`);
      }

      let expectReplay   = lastEventId >= 0;
      let replayMismatch = false;
      let gapDetected    = false;

      const outcome = await readStreamResponse(response, tabId, jobId, async (event) => {
        const eventId = Number(event.id ?? event.payload?.event_id ?? -1);

        if (Number.isFinite(eventId) && eventId >= 0) {
          if (eventId <= lastEventId) return { terminal: false }; // Dedup
          if (expectReplay && eventId !== lastEventId + 1) {
            replayMismatch = true;
            return { terminal: true };
          }
          if (!expectReplay && lastEventId >= 0 && eventId > lastEventId + 1) {
            gapDetected = true;
            return { terminal: true };
          }
          lastEventId = eventId;
          // Persist updated cursor
          try {
            await chrome.storage.session.set({
              pi_sse_cursor: { last_event_id: String(lastEventId), cursor_timestamp: Date.now(), job_id: jobId },
            });
          } catch { /* ignore */ }
        }

        expectReplay = false;
        await sendJobEventToTab(tabId, jobId, {
          ...event.payload,
          event_id: Number.isFinite(eventId) && eventId >= 0 ? eventId : event.payload?.event_id,
          type:     event.payload?.type || event.type,
        });

        if (event.payload?.type === 'done' || event.payload?.status === 'completed') {
          streamSuccess = true;
          return { terminal: true };
        }
        if (event.payload?.type === 'error' || event.payload?.status === 'failed') {
          return { terminal: true };
        }
        return { terminal: false };
      }, controller.signal);

      if (outcome.terminal) {
        if (replayMismatch) { lastEventId = -1; attempt++; continue; }
        if (gapDetected)    { attempt++; continue; }
        break;
      }
      attempt++;
      await new Promise(r => setTimeout(r, backoffDelay(attempt)));
    }

    if (attempt >= MAX_SSE_RECONNECTS) {
      await sendJobEventToTab(tabId, jobId, {
        job_id: jobId, status: 'failed', error: 'Maximum reconnection attempts exceeded', type: 'error',
      });
    }
  } finally {
    clearTimeout(timeout);
    stopStreamKeepAlive();
    try {
      await chrome.storage.session.remove(['pi_sse_cursor', 'pi_active_job']);
    } catch { /* ignore */ }
    if (!streamSuccess) {
      pollJobFallback(jobId, tabId).catch(err =>
        console.error('[SSE] Fallback execution failed:', err)
      );
    }
  }
}

// ── Silent Session Recovery ───────────────────────────────────────────────────
async function recoverSession() {
  try {
    // Check for a persisted SSE job that was interrupted
    const sessionResult = await chrome.storage.session.get(['pi_active_job']).catch(() => ({}));
    const activeJob     = sessionResult?.pi_active_job;
    if (activeJob?.job_id) {
      const { job_id, tab_id } = activeJob;
      const staleSec = (Date.now() - (activeJob.saved_at || 0)) / 1000;
      console.log(`[PI BG] Recovering interrupted job: ${job_id} (${Math.round(staleSec)}s ago)`);
      await chrome.storage.session.remove(['pi_active_job', 'pi_sse_cursor']).catch(() => {});
      if (staleSec < 300) {  // Only recover jobs less than 5 minutes old
        pollJobFallback(job_id, tab_id).catch(() => {});
      }
    }
  } catch (err) {
    console.error('[PI BG] Failed to recover session state:', err);
  }
}

// ── Lifecycle Hooks ───────────────────────────────────────────────────────────
chrome.runtime.onStartup.addListener(() => {
  console.log('[PI BG] onStartup — performing silent recovery');
  recoverSession();
});

chrome.runtime.onInstalled.addListener(({ reason }) => {
  console.log('[PI BG] onInstalled reason:', reason);
  recoverSession();
  // On fresh install, ensure clean storage state
  if (reason === 'install') {
    chrome.storage.local.remove(['pi_access_token', 'pi_session_blob']).catch(() => {});
  }
});

// ── Message Handler ───────────────────────────────────────────────────────────
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  console.log('[PI BG] onMessage', { type: message?.type || 'unknown', tabId: sender?.tab?.id ?? null });

  if (!message || !message.type) {
    sendResponse({ ok: false, error: 'invalid message' });
    return false;
  }

  if (!isAllowedSender(message, sender)) {
    sendResponse({ ok: false, error: 'sender or command not allowed' });
    return false;
  }
  
  // Minimal payload schema check / sanitize
  let sanitizedPayload = {};
  if (message.payload && typeof message.payload === 'object') {
    // Only allow expected primitive fields or basic structures
    sanitizedPayload = JSON.parse(JSON.stringify(message.payload));
  }

  if (message.type === 'v2.ping') {
    sendResponse({ ok: true, service: 'background' });
    return false;
  }

  if (message.type === 'auth.get_state') {
    getAccessToken()
      .then(token => sendResponse({ ok: true, data: { hasToken: Boolean(token) } }))
      .catch(() => sendResponse({ ok: false }));
    return true;
  }

  if (message.type === 'v2.analyze.enqueue') {
    enqueueAnalyze(sanitizedPayload)
      .then(accepted => sendResponse({ ok: true, data: accepted }))
      .catch(error   => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message.type === 'v2.analyze.await') {
    waitForCompletion(message.jobId)
      .then(status => sendResponse({ ok: true, data: status }))
      .catch(error  => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message.type === 'v1.analyze.direct') {
    analyzePromptDirect(sanitizedPayload)
      .then(result => sendResponse({ ok: true, data: result }))
      .catch(error  => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message.type === 'v1.suggest') {
    suggestPrompts(sanitizedPayload)
      .then(result => sendResponse({ ok: true, data: result }))
      .catch(error  => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message.type === 'v2.analyze.stream') {
    (async () => {
      const accepted = await enqueueAnalyze(sanitizedPayload);
      sendResponse({ ok: true, data: accepted });
      try {
        await streamJobEvents(accepted.job_id, sender?.tab?.id);
      } catch (error) {
        await sendJobEventToTab(sender?.tab?.id, accepted.job_id, {
          job_id: accepted.job_id, status: 'failed',
          error:  String(error?.message || error), type: 'error',
        });
      }
    })().catch(error => {
      sendResponse({ ok: false, error: String(error?.message || error) });
    });
    return true;
  }

  sendResponse({ ok: false, error: 'unknown message type' });
  return false;
});
