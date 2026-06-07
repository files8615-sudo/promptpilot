export const ARCHITECTURE_LAWS = [
  "Trust > Growth",
  "Consistency > Speed",
  "Cost Safety > Feature Expansion",
  "VS Code Core Reliability > Growth Surfaces",
] as const;

export const IDENTITY_STATEMENT = "We are an intelligence layer across AI tools" as const;

export const BACKEND_ONLY_OPERATIONS = [
  "prompt_optimization",
  "roi_calculation",
  "scoring",
  "cache_decision",
] as const;

export type ArchitectureLaw = (typeof ARCHITECTURE_LAWS)[number];
export type BackendOnlyOperation = (typeof BACKEND_ONLY_OPERATIONS)[number];
export type ClientSurface = "browser" | "web" | "vscode";

export type BackendBrainEndpoint =
  | "/api/intelligence/optimize"
  | "/api/intelligence/roi"
  | "/api/intelligence/score"
  | "/api/intelligence/cache";

export interface PromptOptimizationRequest {
  requestId: string;
  tenantId: string;
  userId: string;
  surface: ClientSurface;
  inputPrompt: string;
  context: Record<string, unknown>;
  desiredOutcome?: string;
  modelPreference?: string;
}

export interface RoiRequest {
  requestId: string;
  tenantId: string;
  surface: ClientSurface;
  inputTokens: number;
  outputTokens: number;
  estimatedCostUsd: number;
  baselineQuality: number;
  optimizedQuality: number;
}

export interface ScoringRequest {
  requestId: string;
  tenantId: string;
  surface: ClientSurface;
  prompt: string;
  context: Record<string, unknown>;
}

export interface CacheDecisionRequest {
  requestId: string;
  tenantId: string;
  surface: ClientSurface;
  cacheKey: string;
  promptFingerprint: string;
  payload: Record<string, unknown>;
}

export interface BackendBrainResponse<TResult> {
  requestId: string;
  tenantId: string;
  surface: ClientSurface;
  source: "backend";
  result: TResult;
  computedAt: string;
}

export interface PromptOptimizationResult {
  optimizedPrompt: string;
  score: number;
  cacheHit: boolean;
  cacheKey: string | null;
  roiUsd: number;
}

export interface RoiResult {
  savingsUsd: number;
  costUsd: number;
  qualityDelta: number;
  breakEven: boolean;
}

export interface ScoringResult {
  score: number;
  confidence: number;
  rationale: string;
}

export interface CacheDecisionResult {
  cacheable: boolean;
  cacheKey: string | null;
  ttlSeconds: number;
  reason: string;
}

export interface BackendBrainContract {
  optimizePrompt(request: PromptOptimizationRequest): Promise<BackendBrainResponse<PromptOptimizationResult>>;
  calculateRoi(request: RoiRequest): Promise<BackendBrainResponse<RoiResult>>;
  score(request: ScoringRequest): Promise<BackendBrainResponse<ScoringResult>>;
  resolveCache(request: CacheDecisionRequest): Promise<BackendBrainResponse<CacheDecisionResult>>;
}

export interface ClientComputationAttempt {
  surface: ClientSurface;
  operation: BackendOnlyOperation;
  computedLocally: true;
  payload: Record<string, unknown>;
}

export interface ContractViolation {
  code: "CLIENT_SIDE_COMPUTATION_BLOCKED" | "IDENTITY_VIOLATION" | "BACKEND_CONTRACT_MISMATCH";
  message: string;
  surface: ClientSurface;
  operation: BackendOnlyOperation | "identity";
  remediation: string;
}

export class BackendContractViolationError extends Error {
  readonly code: ContractViolation["code"];
  readonly surface: ClientSurface;
  readonly operation: BackendOnlyOperation | "identity";
  readonly remediation: string;

  constructor(violation: ContractViolation) {
    super(violation.message);
    this.name = "BackendContractViolationError";
    this.code = violation.code;
    this.surface = violation.surface;
    this.operation = violation.operation;
    this.remediation = violation.remediation;
  }

  toJSON(): ContractViolation {
    return {
      code: this.code,
      message: this.message,
      surface: this.surface,
      operation: this.operation,
      remediation: this.remediation,
    };
  }
}

export const BACKEND_API_SCHEMA = {
  optimizePrompt: {
    method: "POST",
    path: "/api/intelligence/optimize",
    request: {
      body: "PromptOptimizationRequest",
      ownership: "backend-only",
    },
    response: {
      body: "BackendBrainResponse<PromptOptimizationResult>",
    },
  },
  calculateRoi: {
    method: "POST",
    path: "/api/intelligence/roi",
    request: {
      body: "RoiRequest",
      ownership: "backend-only",
    },
    response: {
      body: "BackendBrainResponse<RoiResult>",
    },
  },
  score: {
    method: "POST",
    path: "/api/intelligence/score",
    request: {
      body: "ScoringRequest",
      ownership: "backend-only",
    },
    response: {
      body: "BackendBrainResponse<ScoringResult>",
    },
  },
  resolveCache: {
    method: "POST",
    path: "/api/intelligence/cache",
    request: {
      body: "CacheDecisionRequest",
      ownership: "backend-only",
    },
    response: {
      body: "BackendBrainResponse<CacheDecisionResult>",
    },
  },
} as const;

const REQUIRED_PROMPT_FIELDS = ["requestId", "tenantId", "userId", "surface", "inputPrompt", "context"] as const;
const REQUIRED_ROI_FIELDS = [
  "requestId",
  "tenantId",
  "surface",
  "inputTokens",
  "outputTokens",
  "estimatedCostUsd",
  "baselineQuality",
  "optimizedQuality",
] as const;
const REQUIRED_SCORING_FIELDS = ["requestId", "tenantId", "surface", "prompt", "context"] as const;
const REQUIRED_CACHE_FIELDS = ["requestId", "tenantId", "surface", "cacheKey", "promptFingerprint", "payload"] as const;

function ensureObject(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new BackendContractViolationError({
      code: "BACKEND_CONTRACT_MISMATCH",
      message: "Request payload must be a plain object.",
      surface: "web",
      operation: "prompt_optimization",
      remediation: "Send a structured JSON object to the backend contract.",
    });
  }

  return value as Record<string, unknown>;
}

function requireFields(payload: Record<string, unknown>, fields: readonly string[], surface: ClientSurface, operation: BackendOnlyOperation): void {
  const missing = fields.filter((field) => payload[field] === undefined || payload[field] === null);
  if (missing.length > 0) {
    throw new BackendContractViolationError({
      code: "BACKEND_CONTRACT_MISMATCH",
      message: `Missing required fields: ${missing.join(", ")}.`,
      surface,
      operation,
      remediation: "Populate the full request contract before calling the backend.",
    });
  }
}

export function validatePromptOptimizationRequest(request: unknown): PromptOptimizationRequest {
  const payload = ensureObject(request);
  requireFields(payload, REQUIRED_PROMPT_FIELDS, (payload.surface as ClientSurface) || "web", "prompt_optimization");
  return payload as unknown as PromptOptimizationRequest;
}

export function validateRoiRequest(request: unknown): RoiRequest {
  const payload = ensureObject(request);
  requireFields(payload, REQUIRED_ROI_FIELDS, (payload.surface as ClientSurface) || "web", "roi_calculation");
  return payload as unknown as RoiRequest;
}

export function validateScoringRequest(request: unknown): ScoringRequest {
  const payload = ensureObject(request);
  requireFields(payload, REQUIRED_SCORING_FIELDS, (payload.surface as ClientSurface) || "web", "scoring");
  return payload as unknown as ScoringRequest;
}

export function validateCacheDecisionRequest(request: unknown): CacheDecisionRequest {
  const payload = ensureObject(request);
  requireFields(payload, REQUIRED_CACHE_FIELDS, (payload.surface as ClientSurface) || "web", "cache_decision");
  return payload as unknown as CacheDecisionRequest;
}

export function rejectLocalComputationAttempt(attempt: ClientComputationAttempt): never {
  throw new BackendContractViolationError({
    code: "CLIENT_SIDE_COMPUTATION_BLOCKED",
    message: `Client-side ${attempt.operation} is forbidden.`,
    surface: attempt.surface,
    operation: attempt.operation,
    remediation: "Route the request to the backend brain and consume the returned decision only.",
  });
}

export function assertBackendOnlyOperation(operation: BackendOnlyOperation, surface: ClientSurface): void {
  throw new BackendContractViolationError({
    code: "CLIENT_SIDE_COMPUTATION_BLOCKED",
    message: `${operation} must be resolved by the backend brain.`,
    surface,
    operation,
    remediation: "Do not derive this value in Browser, Web, or VS Code clients.",
  });
}

export function isBackendOwnedEndpoint(path: string): path is BackendBrainEndpoint {
  return (
    path === "/api/intelligence/optimize" ||
    path === "/api/intelligence/roi" ||
    path === "/api/intelligence/score" ||
    path === "/api/intelligence/cache"
  );
}