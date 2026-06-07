import axios, { AxiosInstance } from 'axios';
import {
  AnalyzePromptRequest,
  AnalyzePromptResponse,
  WorkspaceContextResponse,
  EmbeddingsCacheRequest,
  EmbeddingsCacheResponse,
} from './types';

// Re-export all types so consumers can import from this module
export type {
  AnalyzePromptRequest,
  AnalyzePromptResponse,
  WorkspaceContextResponse,
  EmbeddingsCacheRequest,
  EmbeddingsCacheResponse,
} from './types';


export type AuthTokenProvider = (signal?: AbortSignal) => Promise<string | undefined> | string | undefined;
export type NotifyAuthFailure = (meta?: Record<string, unknown>) => void;
export type SecurityHook = {
  checkPrompt?: (prompt: string) => { allowed: boolean; sanitized?: string; findings?: any[] };
  validateResponse?: (resp: string) => { sanitized?: string };
};

export interface ClientOptions {
  baseUrl: string;
  tokenProvider?: AuthTokenProvider;
  notifyAuthFailure?: NotifyAuthFailure;
  security?: SecurityHook;
  timeoutMs?: number;
}

function normalizeAnalyzePromptResponse(data: any): AnalyzePromptResponse {
  return {
    id: String(data.request_id ?? data.id ?? ''),
    request_id: String(data.request_id ?? data.id ?? ''),
    trace_id: String(data.trace_id ?? ''),
    original_prompt: String(data.original_prompt ?? data.raw_prompt ?? ''),
    optimized_prompt: String(data.optimized_prompt ?? data.best_prompt ?? ''),
    selected_model: String(data.selected_model ?? (data.model_info?.model ?? '')),
    selected_provider: String(data.selected_provider ?? (data.model_info?.provider ?? '')),
    routing_tier: String(data.routing_tier ?? (data.model_info?.tier ?? '')),
    tokens_saved: Number(data.tokens_saved ?? 0),
    precision_metric: Number(data.precision_metric ?? 0),
    complexity: String(data.complexity ?? 'basic'),
    pruned_context: Array.isArray(data.pruned_context) ? data.pruned_context : [],
    analysis_stages: data.analysis_stages ?? {},
    token_usage: data.token_usage ?? {},
    cost: data.cost ?? {},
    analysis: data.analysis ?? {},
    roi_metrics: (data as any).roi_metrics ?? undefined,
  } as AnalyzePromptResponse;
}

export class ApiClient {
  private client: AxiosInstance;
  private baseUrl: string;
  private tokenProvider?: AuthTokenProvider;
  private notifyAuthFailure?: NotifyAuthFailure;
  private security?: SecurityHook;
  private pending = new Map<string, Promise<any>>();
  private timeoutMs: number;

  constructor(options: ClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/$/, '');
    this.tokenProvider = options.tokenProvider;
    this.notifyAuthFailure = options.notifyAuthFailure;
    this.security = options.security;
    this.timeoutMs = options.timeoutMs ?? 30_000;
    this.client = axios.create({ baseURL: this.baseUrl, timeout: this.timeoutMs, headers: { 'Content-Type': 'application/json' } });
    this._attachInterceptors();
  }

  /** Attach auth + error interceptors to `this.client`. Called in constructor and after setBaseUrl(). */
  private _attachInterceptors(): void {
    this.client.interceptors.request.use(async (config) => {
      const token = this.tokenProvider ? await this.tokenProvider() : undefined;
      if (token) {
        config.headers = config.headers ?? {};
        (config.headers as any).Authorization = `Bearer ${token}`;
      }
      return config;
    });

    this.client.interceptors.response.use(
      (resp) => resp,
      (error) => {
        const status = error?.response?.status;
        if (status === 401 || status === 403) {
          this.notifyAuthFailure?.({ status, url: error?.config?.url });
        }
        throw error;
      }
    );
  }

  private async requestWithDedup<T>(key: string, executor: () => Promise<T>): Promise<T> {
    const existing = this.pending.get(key) as Promise<T> | undefined;
    if (existing) {
      return existing;
    }
    const p = executor().finally(() => this.pending.delete(key));
    this.pending.set(key, p as Promise<any>);
    return p;
  }

  async analyzePrompt(
    request: AnalyzePromptRequest,
    onChunk?: (chunk: Partial<AnalyzePromptResponse>) => void,
    signal?: AbortSignal,
  ): Promise<AnalyzePromptResponse> {
    // security check hook (optional)
    if (this.security?.checkPrompt) {
      const check = this.security.checkPrompt(request.prompt);
      if (!check.allowed) {
        throw new Error(`[Security] Request blocked: ${String(check)}`);
      }
      if (check.sanitized) {
        request = { ...request, prompt: check.sanitized };
      }
    }

    // Don't dedup requests with an explicit signal — the caller controls their lifecycle.
    // Dedup only for fire-and-forget calls (no signal).
    const executor = async (): Promise<AnalyzePromptResponse> => {
      const resp = await this.client.post('/v1/optimize', request, { signal });
      const normalized = normalizeAnalyzePromptResponse(resp.data);
      // Notify caller that first response arrived (stage indicator)
      onChunk?.(normalized);
      if (this.security?.validateResponse) {
        const validated = this.security.validateResponse(normalized.optimized_prompt ?? '');
        if (validated.sanitized !== undefined) normalized.optimized_prompt = validated.sanitized;
      }
      return normalized;
    };

    if (signal) {
      // When a signal is provided, skip dedup — let the caller manage concurrency.
      return executor();
    }

    const key = `analyzePrompt:${JSON.stringify(request)}`;
    return await this.requestWithDedup(key, executor);
  }

  async getWorkspaceContext(signal?: AbortSignal): Promise<WorkspaceContextResponse> {
    return await this.requestWithDedup('workspaceContext', async () => {
      const resp = await this.client.get('/vscode/workspace-context', { signal });
      return resp.data as WorkspaceContextResponse;
    });
  }

  async checkEmbeddingsCache(request: EmbeddingsCacheRequest, signal?: AbortSignal): Promise<EmbeddingsCacheResponse> {
    const key = `embeddingsCache:${JSON.stringify(request)}`;
    return await this.requestWithDedup(key, async () => {
      const resp = await this.client.post('/vscode/embeddings/cache', request, { signal });
      const data = resp.data as EmbeddingsCacheResponse;
      if (data.cached && data.result) {
        data.result = normalizeAnalyzePromptResponse(data.result as any);
      }
      return data;
    });
  }

  setBaseUrl(url: string): void {
    this.baseUrl = url.replace(/\/$/, '');
    // Recreate the axios instance with the new base URL, then re-attach interceptors
    // so Bearer-token injection and 401 handling survive the URL change.
    this.client = axios.create({
      baseURL: this.baseUrl,
      timeout: this.timeoutMs,
      headers: { 'Content-Type': 'application/json' },
    });
    this._attachInterceptors();
  }
}

export function createClient(options: ClientOptions): ApiClient {
  return new ApiClient(options);
}
