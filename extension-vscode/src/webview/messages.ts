/**
 * webview/messages.ts
 * ─────────────────────
 * Typed discriminated-union contracts for all webview ↔ extension host messages.
 * Both sides import from this single source of truth — no stringly-typed
 * `command` comparisons scattered across files.
 */

// ── Messages sent FROM the webview TO the extension host ─────────────────────

export type WebviewInboundMessage =
  | AnalyzeMsg
  | LoadFilesMsg
  | LoadCacheMsg
  | SignInMsg
  | SignOutMsg
  | OpenSettingsMsg
  | BypassCacheMsg
  | OpenBillingMsg;  // Req 2 (P0): triggers browser billing flow from webview

export interface AnalyzeMsg {
  command: 'analyze';
  prompt: string;
  files: string[];
  bypassCache?: boolean;
}

export interface LoadFilesMsg {
  command: 'loadFiles';
}

export interface LoadCacheMsg {
  command: 'loadCache';
}

export interface SignInMsg {
  command: 'signIn';
}

export interface SignOutMsg {
  command: 'signOut';
}

export interface OpenSettingsMsg {
  command: 'openSettings';
}

export interface BypassCacheMsg {
  command: 'bypassCache';
  value: boolean;
}

/**
 * Req 2 (P0): Sent from the webview when the user clicks "Upgrade" or
 * "Manage Billing". The extension host opens the billing page in the
 * default browser (vscode.env.openExternal). Optional planCode pre-selects
 * a plan on the billing page.
 */
export interface OpenBillingMsg {
  command: 'openBilling';
  planCode?: string;   // e.g. 'pro' | 'team' — optional pre-selection
}

// ── Messages sent FROM the extension host TO the webview ─────────────────────

export type WebviewOutboundMessage =
  | FilesLoadedMsg
  | AnalysisStartedMsg
  | AnalysisResultMsg
  | AnalysisErrorMsg
  | CacheLoadedMsg
  | AuthStateMsg
  | SettingsChangedMsg
  | SecurityBlockedMsg
  | PlanChangedMsg;   // Req 2 (P0): refresh feature gates without page reload

export interface FilesLoadedMsg {
  command: 'filesLoaded';
  files: Array<{ path: string; name: string; relevanceScore: number; selected: boolean }>;
  blockedCount?: number;
  trustedRequired?: boolean;
}

export interface AnalysisStartedMsg {
  command: 'analysisStarted';
}

export interface AnalysisResultMsg {
  command: 'analysisResult';
  result: import('../store').AnalysisResult;
  roiMetrics: import('../store').ROIMetrics;
}

export interface AnalysisErrorMsg {
  command: 'analysisError';
  error: string;
}

export interface CacheLoadedMsg {
  command: 'cacheLoaded';
  entries: import('../store').CacheEntry[];
}

export interface AuthStateMsg {
  command: 'authState';
  isAuthenticated: boolean;
}

export interface SettingsChangedMsg {
  command: 'settingsChanged';
  settings: {
    enableSemanticCache: boolean;
    enableFilePicker: boolean;
    pricingModel: import('../store').PricingModelKey;
  };
}

export interface SecurityBlockedMsg {
  command: 'securityBlocked';
  reason: string;
}

/**
 * Req 2 (P0) / Req 7 (P1): Sent from extension host → webview after a
 * confirmed subscription upgrade (via WebSocket user.plan.upgraded event
 * + GET /user/subscription refresh). Webview uses this to unlock feature
 * gates without a page reload.
 */
export interface PlanChangedMsg {
  command: 'planChanged';
  plan: string;           // e.g. "Pro"
  plan_code: string;      // e.g. "pro"
  is_pro: boolean;
  quota_used: number;
  quota_limit: number;
  billing_provider: string | null;
  next_renewal: string | null;
}
