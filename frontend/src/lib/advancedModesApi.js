/**
 * Advanced Modes API Service
 * Handles calls to /mode/reasoning, /mode/agent, /mode/developer
 */
import { getAccessToken } from './authToken';

const BASE_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000';

async function getAuthHeaders() {
  const token = getAccessToken();
  if (!token) throw new Error('Not authenticated');
  return {
    'Content-Type': 'application/json',
    Authorization: `Bearer ${token}`,
  };
}

/**
 * Deep Reasoning Mode
 * POST /mode/reasoning
 */
export async function runReasoningMode({ prompt, context = null, signal = null }) {
  const headers = await getAuthHeaders();
  const res = await fetch(`${BASE_URL}/mode/reasoning`, {
    method: 'POST',
    headers,
    body: JSON.stringify({ prompt, context }),
    signal,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
    throw new Error(err.detail || `Request failed (${res.status})`);
  }
  return res.json();
}

/**
 * Agent Mode
 * POST /mode/agent
 */
export async function runAgentMode({
  task,
  maxSteps = 5,
  budgetUsd = 0.10,
  signal = null,
}) {
  const headers = await getAuthHeaders();
  const res = await fetch(`${BASE_URL}/mode/agent`, {
    method: 'POST',
    headers,
    body: JSON.stringify({ task, max_steps: maxSteps, budget_usd: budgetUsd }),
    signal,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
    throw new Error(err.detail || `Request failed (${res.status})`);
  }
  return res.json();
}

/**
 * Developer Mode
 * POST /mode/developer
 */
export async function runDeveloperMode({ rawPrompt, targetMode = 'auto', bypassCache = false }) {
  const headers = await getAuthHeaders();
  const res = await fetch(`${BASE_URL}/mode/developer`, {
    method: 'POST',
    headers,
    body: JSON.stringify({
      raw_prompt: rawPrompt,
      target_mode: targetMode,
      bypass_cache: bypassCache,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
    throw new Error(err.detail || `Request failed (${res.status})`);
  }
  return res.json();
}

/**
 * Abort controller factory — use with signal prop above to cancel in-flight requests.
 * Usage:
 *   const ctrl = createAbortController();
 *   runAgentMode({ task, signal: ctrl.signal });
 *   // later: ctrl.abort();
 */
export function createAbortController() {
  return new AbortController();
}
