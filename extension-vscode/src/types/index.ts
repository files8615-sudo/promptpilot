/**
 * types/index.ts
 * Central barrel for all shared interfaces and type aliases.
 * No runtime code — import-only.
 */

// ── Re-export domain types from their canonical home ──────────────────────────
export type {
  AnalysisResult,
  WorkspaceFile,
  CacheEntry,
  PromptPattern,
  ROIMetrics,
  SessionStats,
  PricingModelKey,
} from '../store';

export { PRICING_MODELS, DEFAULT_PRICING_MODEL } from '../store';

// ── API contract types ─────────────────────────────────────────────────────────
export type {
  AnalyzePromptRequest,
  AnalyzePromptResponse,
  EmbeddingsCacheRequest,
  EmbeddingsCacheResponse,
} from '../services/ApiService';

// ── Auth types ────────────────────────────────────────────────────────────────
export type { AuthTokenProvider } from '../auth/AuthService';

// ── Transport types ───────────────────────────────────────────────────────────
export type { PlatformEvent } from '../transport/EventClient';

// ── Webview message types ─────────────────────────────────────────────────────
export type {
  WebviewInboundMessage,
  WebviewOutboundMessage,
} from '../webview/messages';

// ── Common utility types ───────────────────────────────────────────────────────
export type LogLevel = 'debug' | 'info' | 'warn' | 'error';
export type LogMeta  = Record<string, unknown>;

export type Disposable = { dispose(): void };
