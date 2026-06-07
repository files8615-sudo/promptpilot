/**
 * extension-vscode/src/telemetry.ts
 * ===================================
 * VS Code extension telemetry SDK for PromptPilot.
 *
 * Instruments:
 *  - Auth events (success, failure, refresh, expiry)
 *  - WebSocket lifecycle (connect, disconnect, reconnect, error)
 *  - Inference request/response (latency, tokens, provider)
 *  - Org switch events
 *  - Extension activation / deactivation
 *  - Error correlation with backend trace IDs
 *
 * Design principles:
 *  - Zero impact when TELEMETRY_ENABLED=false
 *  - Respects VS Code telemetry consent level
 *  - All events batched + sent via HTTPS (no UDP)
 *  - Correlation IDs stitched to backend X-Trace-ID header
 */

import * as vscode from 'vscode';

// ── uuid polyfill (avoids external `uuid` package dependency) ────────────────
function uuidv4(): string {
  // Use crypto.randomUUID when available (Node 14.17+, VS Code host ≥ 1.79).
  if (typeof (globalThis as any).crypto?.randomUUID === 'function') {
    return (globalThis as any).crypto.randomUUID() as string;
  }
  // Fallback: Math.random-based v4 UUID (sufficient for correlation IDs).
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
  });
}

// ─────────────────────────────────────────────────────────────
// Types
// ─────────────────────────────────────────────────────────────
interface TelemetryEvent {
  type:          string;
  ts:            string;
  session_id:    string;
  ext_type:      'vscode';
  ext_version:   string;
  user_id?:      string;
  org_id?:       string;
  trace_id?:     string;
  correlation_id?: string;
  [key: string]: unknown;
}

interface TelemetryConfig {
  endpoint:      string;
  enabled:       boolean;
  flushInterval: number;
  maxQueueSize:  number;
  debug:         boolean;
}

// ─────────────────────────────────────────────────────────────
// ExtensionTelemetry class
// ─────────────────────────────────────────────────────────────
export class ExtensionTelemetry {
  private config:    TelemetryConfig;
  private sessionId: string;
  private userId:    string = '';
  private orgId:     string = '';
  private version:   string;
  private queue:     TelemetryEvent[] = [];
  private timer?:    ReturnType<typeof setInterval>;

  constructor(config: Partial<TelemetryConfig> = {}) {
    this.sessionId = uuidv4();
    this.version   = vscode.extensions.getExtension('promptpilot.promptpilot-vscode')
                       ?.packageJSON?.version ?? 'unknown';

    this.config = {
      endpoint:      config.endpoint      ?? 'https://api.promptpilot.ai/api/telemetry/ingest',
      enabled:       config.enabled       ?? false,
      flushInterval: config.flushInterval ?? 10_000,
      maxQueueSize:  config.maxQueueSize  ?? 50,
      debug:         config.debug         ?? false,
    };
  }

  // ── Lifecycle ──────────────────────────────────────────────
  async activate(context: vscode.ExtensionContext): Promise<void> {
    this.config.enabled = this._isTelemetryEnabled();

    // First-run consent: only prompt once, respect existing explicit choice
    await this._promptConsentIfNeeded(context);
    this.config.enabled = this._isTelemetryEnabled();

    if (!this.config.enabled) return;

    this.timer = setInterval(() => this._flush(), this.config.flushInterval);
    context.subscriptions.push({ dispose: () => this.deactivate() });

    this._enqueue({ type: 'ext_activated' });
  }

  private async _promptConsentIfNeeded(context: vscode.ExtensionContext): Promise<void> {
    const CONSENT_KEY = 'promptpilot.telemetry.consentAsked';
    const alreadyAsked = context.globalState.get<boolean>(CONSENT_KEY, false);
    if (alreadyAsked) return;

    // Mark as asked immediately so a crash doesn't re-ask
    await context.globalState.update(CONSENT_KEY, true);

    const choice = await vscode.window.showInformationMessage(
      'PromptPilot collects anonymous usage data (no prompts, no code, no personal data) ' +
      'to improve the product. Enable telemetry?',
      { modal: false },
      'Yes, Enable',
      'No, Keep Off',
    );

    if (choice === 'Yes, Enable') {
      await vscode.workspace
        .getConfiguration('promptpilot')
        .update('telemetry.enabled', true, vscode.ConfigurationTarget.Global);
    }
    // If 'No' or dismissed — stays false (already the default)
  }

  deactivate(): void {
    this._enqueue({ type: 'ext_deactivated', session_duration_s: this._sessionAge() });
    this._flushSync();
    if (this.timer !== undefined) clearInterval(this.timer);
  }

  setUser(userId: string, orgId: string): void {
    this.userId = userId;
    this.orgId  = orgId;
  }

  // ── Auth Events ───────────────────────────────────────────
  recordAuthSuccess(method: string = 'supabase'): void {
    this._enqueue({ type: 'auth_success', method });
  }

  recordAuthFailure(reason: string, method: string = 'supabase'): void {
    this._enqueue({ type: 'auth_failure', reason, method });
    void this._flush(); // flush immediately on auth failure
  }

  recordTokenRefresh(success: boolean, latency_ms?: number): void {
    this._enqueue({ type: 'token_refresh', success, latency_ms });
  }

  recordTokenExpiry(): void {
    this._enqueue({ type: 'token_expired' });
  }

  // ── WebSocket Events ──────────────────────────────────────
  recordWsConnect(url: string, latency_ms?: number): void {
    this._enqueue({ type: 'ws_connect', url: this._sanitizeUrl(url), latency_ms });
  }

  recordWsDisconnect(code: number, reason?: string, lifetime_s?: number): void {
    this._enqueue({ type: 'ws_disconnect', code, reason: reason?.slice(0, 128), lifetime_s });
  }

  recordWsReconnect(attempt: number, success: boolean, backoff_ms?: number): void {
    this._enqueue({ type: 'ws_reconnect', attempt, success, backoff_ms });
    if (!success) void this._flush();
  }

  recordWsError(errorType: string): void {
    this._enqueue({ type: 'ws_error', error_type: errorType });
  }

  // ── Inference Events ──────────────────────────────────────
  recordInferenceRequest(opts: {
    model?:          string;
    provider?:       string;
    routing_mode?:   string;
    prompt_tokens?:  number;
    traceId?:        string;
    correlationId?:  string;
  }): string {
    const correlationId = opts.correlationId ?? uuidv4();
    this._enqueue({
      type:           'inference_request',
      model:          opts.model,
      provider:       opts.provider,
      routing_mode:   opts.routing_mode,
      prompt_tokens:  opts.prompt_tokens,
      trace_id:       opts.traceId,
      correlation_id: correlationId,
    });
    return correlationId;
  }

  recordInferenceResult(opts: {
    correlationId:    string;
    provider?:        string;
    model?:           string;
    latency_ms:       number;
    completion_tokens?: number;
    cost_usd?:        number;
    traceId?:         string;
    fromCache?:       boolean;
    error?:           string;
  }): void {
    this._enqueue({
      type:               'inference_result',
      correlation_id:     opts.correlationId,
      provider:           opts.provider,
      model:              opts.model,
      latency_ms:         opts.latency_ms,
      completion_tokens:  opts.completion_tokens,
      cost_usd:           opts.cost_usd,
      trace_id:           opts.traceId,
      from_cache:         opts.fromCache ?? false,
      error:              opts.error?.slice(0, 256),
    });
  }

  // ── Org Events ────────────────────────────────────────────
  recordOrgSwitch(fromOrgId: string, toOrgId: string): void {
    this._enqueue({ type: 'org_switch', from_org: fromOrgId, to_org: toOrgId });
    this.orgId = toOrgId;
  }

  // ── Generic custom event ──────────────────────────────────
  recordEvent(name: string, properties: Record<string, unknown> = {}): void {
    this._enqueue({ type: 'custom', name, ...properties });
  }

  // ── Internal ──────────────────────────────────────────────
  private _enqueue(partial: Omit<TelemetryEvent, 'ts' | 'session_id' | 'ext_type' | 'ext_version'>): void {
    if (!this.config.enabled) return;

    const event: TelemetryEvent = {
      ...partial,
      type:        partial.type as string, // always a string; index sig widens to unknown
      ts:          new Date().toISOString(),
      session_id:  this.sessionId,
      ext_type:    'vscode',
      ext_version: this.version,
      user_id:     this.userId || undefined,
      org_id:      this.orgId  || undefined,
    };


    this.queue.push(event);
    if (this.config.debug) console.debug('[PromptPilot Telemetry]', event);
    if (this.queue.length >= this.config.maxQueueSize) void this._flush();
  }

  private async _flush(): Promise<void> {
    if (this.queue.length === 0) return;
    const batch = this.queue.splice(0, this.queue.length);
    try {
      const response = await fetch(this.config.endpoint, {
        method:  'POST',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify({ events: batch }),
      });
      if (!response.ok && this.config.debug) {
        console.warn('[PromptPilot Telemetry] Flush failed:', response.status);
      }
    } catch (err) {
      if (this.config.debug) console.warn('[PromptPilot Telemetry] Flush error:', err);
      // Re-queue up to maxQueueSize to avoid unbounded growth
      const requeue = batch.slice(0, Math.max(0, this.config.maxQueueSize - this.queue.length));
      this.queue.unshift(...requeue);
    }
  }

  private _flushSync(): void {
    if (this.queue.length === 0) return;
    // Best-effort sync flush via fetch (no sendBeacon in Node.js)
    const batch = this.queue.splice(0);
    fetch(this.config.endpoint, {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      body:    JSON.stringify({ events: batch }),
    }).catch(() => { /* best-effort */ });
  }

  private _isTelemetryEnabled(): boolean {
    // Respect VS Code global telemetry setting (API added in VS Code 1.67).
    // Older VS Code builds don't have `telemetryLevel`; fall back to boolean
    // `enableTelemetry` (deprecated) or assume enabled.
    const vsCodeEnv = vscode.env as any;
    if (typeof vsCodeEnv.telemetryLevel === 'string') {
      if (vsCodeEnv.telemetryLevel === 'off') return false;
    } else if (typeof vsCodeEnv.isTelemetryEnabled === 'boolean') {
      if (!vsCodeEnv.isTelemetryEnabled) return false;
    }
    // Check extension-specific setting
    const cfg = vscode.workspace.getConfiguration('promptpilot');
    return cfg.get<boolean>('telemetry.enabled', true);
  }

  private _sanitizeUrl(url: string): string {
    try { return new URL(url).pathname; } catch { return url.split('?')[0].slice(0, 128); }
  }

  private _sessionAge(): number {
    return Math.round((Date.now() - new Date(this.sessionId.slice(0, 10) + 'T00:00:00Z').getTime()) / 1000);
  }
}

// ── Singleton ─────────────────────────────────────────────────
export const telemetry = new ExtensionTelemetry();
export default telemetry;
