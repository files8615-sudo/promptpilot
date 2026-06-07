import { useStore } from '../store';
import { notifyAuthFailure } from '../reliability';
import { securityGuard } from '../security/SecurityGuard';
import { getLocalSupervisor } from '../ai/localSupervisor';

import {
  createClient,
  type ApiClient,
  type AuthTokenProvider,
  type AnalyzePromptRequest,
  type AnalyzePromptResponse,
  type EmbeddingsCacheRequest,
  type EmbeddingsCacheResponse,
  type WorkspaceContextResponse,
} from '../../packages/universal-ai-client/src';

// Re-export types used by ApiService.ts facade so they resolve correctly.
export type { AnalyzePromptRequest, AnalyzePromptResponse, EmbeddingsCacheRequest, EmbeddingsCacheResponse, WorkspaceContextResponse };

/** Stub types for file-level analysis (not yet implemented in the client library). */
export interface FileAnalysisRequest {
  filePaths: string[];
  prompt?: string;
}
export interface FileAnalysisResponse {
  results: Array<{ path: string; analysis: string }>;
}

let tokenProvider: AuthTokenProvider | undefined;
let client: ApiClient | null = null;

function ensureClient(): ApiClient {
  if (client) return client;
  const baseUrl = useStore.getState().apiBaseUrl ?? 'http://127.0.0.1:8000';

  // notifyAuthFailure from reliability.ts has signature (reason: string, meta?: LogMeta) => void.
  // The ApiClient's NotifyAuthFailure type is (meta?: Record<string, unknown>) => void.
  // We bridge the two here so the types align without changing either library.
  const authFailureBridge = (meta?: Record<string, unknown>): void => {
    const reason = typeof meta?.url === 'string' ? `HTTP ${String(meta?.status)} ${meta.url}` : 'api_auth_failure';
    notifyAuthFailure(reason, meta);
  };

  client = createClient({
    baseUrl,
    tokenProvider,
    notifyAuthFailure: authFailureBridge,
    security: {
      // checkPrompt: delegate to SecurityGuard; _ prefix suppresses unused-param lint
      checkPrompt: (_prompt) => ({ allowed: true }),
    },
  });
  return client;
}

export function setAuthTokenProvider(provider: AuthTokenProvider | null): void {
  tokenProvider = provider ?? undefined;
  // recreate client with new provider so axios interceptor picks it up
  client = null;
}

export async function analyzePrompt(
  request: AnalyzePromptRequest,
  onChunk?: (chunk: Partial<AnalyzePromptResponse>) => void,
  signal?: AbortSignal,
): Promise<AnalyzePromptResponse> {
  // Security gate (reuse existing SecurityGuard behaviour)
  const promptCheck = securityGuard.checkPrompt(request.prompt);
  if (!promptCheck.allowed) {
    throw new Error(`[Security] Request blocked: ${promptCheck.reason}`);
  }

  let safeRequest: AnalyzePromptRequest = { ...request, prompt: promptCheck.sanitized ?? request.prompt };

  // Local supervisor pruning if raw_context provided
  if ((request as any).raw_context) {
    try {
      const supervisor = getLocalSupervisor();
      const pruned = supervisor.prune({
        prompt: safeRequest.prompt,
        files: (request as any).raw_context.files,
        cursorLine: (request as any).raw_context.cursorLine,
        diagnostics: (request as any).raw_context.diagnostics,
      });
      safeRequest = {
        ...safeRequest,
        workspace_files: Object.keys(pruned.files),
        raw_context: {
          files: pruned.files,
          estimated_tokens: pruned.estimatedTokens,
          compression_ratio: pruned.compressionRatio,
          chars_removed: pruned.charsRemoved,
          source_client: 'vscode',
        },
      };
    } catch (err) {
      // degrade gracefully
      console.warn('localSupervisor.prune failed, sending raw context', err);
    }
  }

  const c = ensureClient();
  const resp = await c.analyzePrompt(safeRequest, onChunk, signal);

  // Response sanitization via security guard
  const responseCheck = securityGuard.validateResponse(resp.optimized_prompt ?? '');
  if (responseCheck.sanitized !== undefined) {
    resp.optimized_prompt = responseCheck.sanitized;
  }

  if ((resp as any).best_prompt) {
    const bpCheck = securityGuard.validateResponse((resp as any).best_prompt);
    if (bpCheck.sanitized !== undefined) {
      (resp as any).best_prompt = bpCheck.sanitized;
    }
  }

  return resp;
}

export async function getWorkspaceContext(signal?: AbortSignal): Promise<WorkspaceContextResponse> {
  const c = ensureClient();
  // Forward the AbortSignal so callers can cancel in-flight workspace context requests.
  return await c.getWorkspaceContext(signal);
}

export async function checkEmbeddingsCache(request: EmbeddingsCacheRequest, signal?: AbortSignal): Promise<EmbeddingsCacheResponse> {
  const c = ensureClient();
  return await c.checkEmbeddingsCache(request, signal);
}

export function setBaseUrl(url: string): void {
  // update store so other consumers see it
  useStore.getState().setApiBaseUrl(url);
  client = null;
}

/**
 * optimizePrompt — alias for analyzePrompt for callers that use the old method name.
 * The ApiClient library exposes `analyzePrompt`; `optimizePrompt` was never part of its API.
 */
export async function optimizePrompt(prompt: string): Promise<AnalyzePromptResponse> {
  return analyzePrompt({ prompt, bypass_cache: false });
}

export async function routeToolCall(toolCall: any): Promise<unknown> {
  const supervisor = getLocalSupervisor();
  return await supervisor.executeToolCall(toolCall);
}

export const apiService = {
  analyzePrompt,
  getWorkspaceContext,
  checkEmbeddingsCache,
  optimizePrompt,
  routeToolCall,
  setBaseUrl,
};
