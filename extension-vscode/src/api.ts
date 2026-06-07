// Shim: delegate API surface to the extracted client adapter.
export * from '../packages/universal-ai-client/src/types';

export type { FileAnalysisRequest, FileAnalysisResponse } from './services/clientAdapter';
export { apiService, setAuthTokenProvider, setBaseUrl, routeToolCall } from './services/clientAdapter';
