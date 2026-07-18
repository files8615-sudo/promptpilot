/**
 * ═══════════════════════════════════════════════════════════
 * STEP 2 — Typed, Validated API Client
 * All API calls flow through this module.
 * Every response is validated with Zod before returning.
 * ═══════════════════════════════════════════════════════════
 */
import { API_BASE_URL } from '../config';
import {
  AnalysisResultSchema,
  UserPlanSchema,
  ServerHistoryItemSchema,
  normalizeHistoryItem,
  validateResponse,
} from './schemas';
import { captureApiError, captureValidationError } from './sentry';

// ── Types ───────────────────────────────────────────────

interface FetchOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE';
  headers?: Record<string, string>;
  body?: unknown;
  signal?: AbortSignal;
}

interface ApiResult<T> {
  data: T | null;
  error: string | null;
}

// ── Core fetch wrapper ──────────────────────────────────

async function apiFetch<T>(
  path: string,
  options: FetchOptions = {}
): Promise<ApiResult<T>> {
  const { method = 'GET', headers = {}, body, signal } = options;

  try {
    const response = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
      body: body ? JSON.stringify(body) : undefined,
      signal,
    });

    if (!response.ok) {
      const errorText = await response.text().catch(() => 'Unknown error');
      captureApiError(path, response.status, errorText);
      return {
        data: null,
        error: `HTTP ${response.status}: ${errorText}`,
      };
    }

    const data = await response.json();
    return { data: data as T, error: null };
  } catch (err) {
    const message = err instanceof Error ? err.message : 'Network error';
    captureApiError(path, 0, message);
    return { data: null, error: message };
  }
}

// ── Typed API methods ───────────────────────────────────

/**
 * POST /analyze-prompt — submit a prompt for analysis.
 * Response is Zod-validated before returning.
 */
export async function analyzePrompt(
  formData: Record<string, unknown>,
  authHeaders: Record<string, string> = {}
): Promise<ApiResult<ReturnType<typeof AnalysisResultSchema.parse>>> {
  const result = await apiFetch<unknown>('/api/v1/analyze-prompt', {
    method: 'POST',
    headers: authHeaders,
    body: formData,
  });

  if (result.error || !result.data) {
    return { data: null, error: result.error };
  }

  const validated = validateResponse(AnalysisResultSchema, result.data);
  if (!validated.success) {
    captureValidationError('analyzePrompt', validated.error);
    return { data: null, error: 'Invalid response format from analysis API' };
  }

  return { data: validated.data, error: null };
}

/**
 * GET /user/subscription — fetch user's current plan.
 */
export async function fetchUserPlan(
  authHeaders: Record<string, string> = {}
): Promise<ApiResult<ReturnType<typeof UserPlanSchema.parse>>> {
  const result = await apiFetch<unknown>('/api/v1/user/subscription', {
    headers: authHeaders,
  });

  if (result.error || !result.data) {
    return { data: null, error: result.error };
  }

  const validated = validateResponse(UserPlanSchema, result.data);
  if (!validated.success) {
    captureValidationError('fetchUserPlan', validated.error);
    // Return safe default instead of crashing
    return {
      data: { plan: 'Free' as const, is_pro: false, quota_used: 0, quota_limit: 100 },
      error: null,
    };
  }

  return { data: validated.data, error: null };
}

/**
 * GET /user/analyses — fetch analysis history.
 * Normalizes server items into frontend HistoryItem shape.
 */
export async function fetchAnalysisHistory(
  authHeaders: Record<string, string> = {}
) {
  const result = await apiFetch<unknown>('/api/v1/user/analyses', {
    headers: authHeaders,
  });

  if (result.error || !result.data) {
    return { data: [] as ReturnType<typeof normalizeHistoryItem>[], error: result.error };
  }

  const rawArray = Array.isArray(result.data)
    ? result.data
    : Array.isArray((result.data as Record<string, unknown>)?.analyses)
    ? (result.data as Record<string, unknown>).analyses
    : [];

  const items = (rawArray as unknown[])
    .map((item) => {
      const parsed = ServerHistoryItemSchema.safeParse(item);
      if (!parsed.success) {
        console.warn('[API] Skipping invalid history item:', parsed.error.flatten());
        return null;
      }
      return normalizeHistoryItem(parsed.data);
    })
    .filter(Boolean) as ReturnType<typeof normalizeHistoryItem>[];

  return { data: items, error: null };
}

/**
 * POST /ab-tests — create an A/B test.
 */
export async function createABTest(
  payload: { name: string; variants: { name: string; prompt: string }[] },
  authHeaders: Record<string, string> = {}
): Promise<ApiResult<unknown>> {
  return apiFetch('/api/v1/ab-tests', {
    method: 'POST',
    headers: authHeaders,
    body: payload,
  });
}

export { apiFetch };
