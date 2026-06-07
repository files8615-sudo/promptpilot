/**
 * Axios-compatible API shim.
 * SubscriptionManager imports this as a default export.
 * We use fetch under the hood to keep the dependency simple.
 *
 * Uses API_BASE_URL from config.js so requests go directly to the
 * backend server rather than relying on the Vite proxy rewrite.
 *
 * Auth header injection: automatically attaches `Authorization: Bearer <token>`
 * from the active Supabase session so individual callers don't need to pass it.
 */
import { API_BASE_URL } from './config';
import { supabase } from './supabaseClient';

function resolveUrl(url) {
  // If the URL is already absolute (http:// or https://), use as-is
  if (/^https?:\/\//.test(url)) return url;
  // Otherwise prepend the backend base URL
  return `${API_BASE_URL}${url.startsWith('/') ? '' : '/'}${url}`;
}

/**
 * Returns an Authorization header object if a Supabase session is active,
 * otherwise returns an empty object (for public/unauthenticated endpoints).
 */
async function _getAuthHeader() {
  try {
    const { data: { session } } = await supabase.auth.getSession();
    if (session?.access_token) {
      return { Authorization: `Bearer ${session.access_token}` };
    }
  } catch {
    // Never block a request due to a session-lookup failure
  }
  return {};
}

const api = {
  post: async (url, data = {}, config = {}) => {
    const authHeader = await _getAuthHeader();
    const resp = await fetch(resolveUrl(url), {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...authHeader,
        ...(config.headers || {}),   // caller headers override (allows explicit overrides)
      },
      body: JSON.stringify(data),
    });
    const json = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(json.detail || `HTTP ${resp.status}`);
    return { data: json, status: resp.status };
  },

  get: async (url, config = {}) => {
    const authHeader = await _getAuthHeader();
    const resp = await fetch(resolveUrl(url), {
      headers: {
        'Content-Type': 'application/json',
        ...authHeader,
        ...(config.headers || {}),
      },
    });
    const json = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(json.detail || `HTTP ${resp.status}`);
    return { data: json, status: resp.status };
  },

  delete: async (url, config = {}) => {
    const authHeader = await _getAuthHeader();
    const resp = await fetch(resolveUrl(url), {
      method: 'DELETE',
      headers: {
        'Content-Type': 'application/json',
        ...authHeader,
        ...(config.headers || {}),
      },
    });
    const json = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(json.detail || `HTTP ${resp.status}`);
    return { data: json, status: resp.status };
  },
};

export default api;
