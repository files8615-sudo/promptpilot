/**
 * services/ApiService.ts
 * ───────────────────────
 * Re-exports the existing `apiService` singleton and all its public types
 * under the canonical `services/` path.
 *
 * The implementation in `src/services/clientAdapter.ts` is unchanged — this is a pure
 * façade so the rest of the codebase can `import from 'services/ApiService'`
 * without depending on the flat-root api.ts location.
 */
export {
  apiService,
  setAuthTokenProvider,
  type AnalyzePromptRequest,
  type AnalyzePromptResponse,
  type EmbeddingsCacheRequest,
  type EmbeddingsCacheResponse,
  type WorkspaceContextResponse,
  type FileAnalysisRequest,
  type FileAnalysisResponse,
} from '../services/clientAdapter';

