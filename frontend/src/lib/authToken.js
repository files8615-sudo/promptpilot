let accessToken = null;

export function setAccessToken(token) {
  accessToken = token || null;
}

export function clearAccessToken() {
  accessToken = null;
}

export function getAccessToken() {
  return accessToken;
}

export function authHeaders(extra = {}) {
  const headers = { ...extra };
  
  // Add auth token if available
  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }
  
  // In development (no token), include loadtest bypass header to allow unauthenticated requests
  // This requires ENABLE_LOADTEST_BYPASS=true on the backend
  if (!accessToken && import.meta.env.DEV) {
    headers['X-Loadtest-Bypass'] = '1';
  }
  
  return headers;
}
