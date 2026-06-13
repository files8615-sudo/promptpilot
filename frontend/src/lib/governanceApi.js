/**
 * Governance API client — typed wrappers around /api/governance/*
 */
import axios from 'axios';
import { getAccessToken } from './authToken';

const BASE = import.meta.env.VITE_API_URL || '';

const gov = axios.create({
  baseURL: `${BASE}/api/governance`,
  withCredentials: true,
});

gov.interceptors.request.use((config) => {
  const token = getAccessToken();
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

// ── Overview ──────────────────────────────────────────────────
export const fetchOverview = () => gov.get('/overview').then(r => r.data);

// ── Metrics ───────────────────────────────────────────────────
export const fetchMetrics = () => gov.get('/metrics/overview').then(r => r.data);

// ── Requests / traces ─────────────────────────────────────────
export const fetchRequests = (params = {}) =>
  gov.get('/requests', { params }).then(r => r.data);

export const fetchRequestDetail = (id) =>
  gov.get(`/request/${id}`).then(r => r.data);

// ── Cache ─────────────────────────────────────────────────────
export const fetchCacheInsights = () => gov.get('/cache/insights').then(r => r.data);

// ── Routing ───────────────────────────────────────────────────
export const fetchRoutingStatus = () => gov.get('/routing/status').then(r => r.data);

// ── Safety ────────────────────────────────────────────────────
export const fetchSafetyEvents = (params = {}) =>
  gov.get('/safety/events', { params }).then(r => r.data);

// ── DLQ ───────────────────────────────────────────────────────
export const fetchDlqStatus = () => gov.get('/reliability/dlq').then(r => r.data);

// ── Cost ─────────────────────────────────────────────────────
export const fetchCostUsage = (params = {}) =>
  gov.get('/cost/usage', { params }).then(r => r.data);

// ── Learning / drift ─────────────────────────────────────────
export const fetchDrift = () => gov.get('/learning/drift').then(r => r.data);

// ── Audit log ─────────────────────────────────────────────────
export const fetchAuditLogs = (params = {}) =>
  gov.get('/audit/logs', { params }).then(r => r.data);

// ── Control panel ─────────────────────────────────────────────
export const previewControlChange = (payload) =>
  gov.post('/control/preview', payload).then(r => r.data);

export const applyControlChange = (payload) =>
  gov.post('/control/apply', payload).then(r => r.data);

// ── Stability limiter stats ───────────────────────────────────
export const fetchStabilityStats = () =>
  fetchOverview().then(d => d.stability_limiter || {});
