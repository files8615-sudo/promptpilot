import { create } from 'zustand';

// ─── Pricing Models: user-selectable, real market rates ──────────────────────
// Rates match services/costing.py PROVIDER_COSTS_USD_PER_1M (input/output split)
export const PRICING_MODELS = {
  'groq-llama-3-8b':        { label: 'Groq Llama 3.1 8B',    inputPer1K: 0.00005,  outputPer1K: 0.00008  },
  'groq-llama-3':           { label: 'Groq Llama 3.3 70B',   inputPer1K: 0.00059,  outputPer1K: 0.00079  },
  'gemini-flash':           { label: 'Gemini 2.0 Flash',     inputPer1K: 0.000075, outputPer1K: 0.0003   },
  'claude-haiku':           { label: 'Claude Haiku 3.5',     inputPer1K: 0.00025,  outputPer1K: 0.00125  },
  'claude-sonnet':          { label: 'Claude Sonnet 4.5',    inputPer1K: 0.003,    outputPer1K: 0.015    },
  'gpt-4o-mini':            { label: 'GPT-4o Mini',          inputPer1K: 0.00015,  outputPer1K: 0.0006   },
  'gpt-4o':                 { label: 'GPT-4o',               inputPer1K: 0.005,    outputPer1K: 0.015    },
} as const;

export type PricingModelKey = keyof typeof PRICING_MODELS;
export const DEFAULT_PRICING_MODEL: PricingModelKey = 'groq-llama-3';

// ── Plan cost constants (INR) ─────────────────────────────────────────────────
// Mirrors services/plan_config.py PLAN_PRICING exactly.
export const PLAN_COSTS_INR = {
  free:       0,
  starter:    99,
  pro:        599,
  team:       1999,
  enterprise: 0,   // custom
} as const;

export const PLAN_NAMES = {
  free:       'Free',
  starter:    'Starter',
  pro:        'Pro',
  team:       'Team',
  enterprise: 'Enterprise',
} as const;

// Pro plan monthly cost in USD (used for "already profitable" calculation)
const PRO_MONTHLY_COST_USD = PLAN_COSTS_INR.pro / 83;   // ₹599 ÷ 83 ≈ $7.22
const PRO_HOURLY_COST_USD  = PRO_MONTHLY_COST_USD / (30 * 8);

export interface AnalysisResult {
  id: string;
  originalPrompt: string;
  optimizedPrompt: string;
  tokensSaved: number;
  precisionMetric: number;
  complexity: 'auto' | 'basic' | 'intermediate' | 'advanced' | 'expert';
  selectedModel: string;
  prunedContext: string[];
  timestamp: number;
  /** Backend-authoritative ROI — persisted alongside analysis for cache hit replay. */
  roi_metrics?: {
    cost_saved_usd: number;
    tokens_saved: number;
    compression_pct: number;
    quality_delta: number;
    retries_avoided: number;
    actual_cost_usd?: number;
  };
}

export interface WorkspaceFile {
  path: string;
  name: string;
  relevanceScore: number;
  selected: boolean;
}

export interface CacheEntry {
  query: string;
  embedding: number[];
  response: AnalysisResult;
  timestamp: number;
}

// Local cache TTL: entries older than this are discarded to prevent split-brain
// scenarios where the extension serves a stale result that the backend has evicted
// from Redis. 10 min aligns with the backend's default Redis semantic cache TTL.
const LOCAL_CACHE_TTL_MS = 10 * 60 * 1000; // 10 minutes

// ─── Behavioral Pattern Tracking ─────────────────────────────────────────────
export interface PromptPattern {
  /** How many tokens the original prompt contained */
  originalTokens: number;
  /** Token reduction percentage achieved */
  reductionPct: number;
  /** Prompt complexity tier */
  complexity: string;
  /** Was it a cache hit */
  cacheHit: boolean;
}

// ─── Phase 1 Slices: ROI history, Efficiency Timeline, Task Success ───────────

/** Lightweight per-request ROI summary persisted in the sliding window. */
export interface PipelineROISummary {
  traceId:          string;
  ts:               number;
  tokensBefore:     number;
  tokensAfter:      number;
  tokenReductionPct: number;
  costBeforeUsd:    number;
  costAfterUsd:     number;
  costSavedUsd:     number;
  grade:            string;   // e.g. 'A'
  efficiencyScore:  number;   // 0–100
  model:            string;
}

/** One data point for the AI Learning Timeline (persisted across sessions). */
export interface EfficiencyHistoryEntry {
  ts:    number;
  score: number;   // 0–100
  grade: string;   // 'A+' | 'A' | 'B' | 'C' | 'D' | 'F'
}

/** Task success signals captured after an AI send. */
export interface TaskSuccessHistoryEntry {
  traceId:        string;
  ts:             number;
  successPct:     number;   // 0–100
  errorsCleared:  boolean;
  testsPassed:    boolean | null;   // null = no tests found
  buildSucceeded: boolean | null;   // null = no build detected
  oneRequest:     boolean;
  costSavedUsd:   number;
  filesAnalyzed:  number;
}

// Maximum window sizes — prevents unbounded globalState growth
const MAX_RECENT_RESULTS     = 30;
const MAX_EFFICIENCY_HISTORY = 90;   // ~90 days
const MAX_TASK_HISTORY       = 50;

export interface ROIMetrics {
  /** Backend-authoritative: cost_saved_usd from roi_metrics */
  cost_saved_usd: number;
  /** Backend-authoritative: compression_pct */
  compression_pct: number;
  /** Backend-authoritative: tokens_saved */
  tokens_saved: number;
  /** Backend-authoritative: retries_avoided (from predictability_report) */
  retries_avoided: number;
  /** Backend-authoritative: quality_delta */
  quality_delta: number;
  /** Was this a cache hit (local or server)? */
  cacheHit: boolean;
  /** Simulated team cache hit for FOMO engine */
  isTeamHit: boolean;
  /** Original token count from backend */
  originalTokens: number;
  /** Optimized token count from backend */
  optimizedTokens: number;
  /** The pricing model the user has selected (display-only, never for computation) */
  pricingModel: PricingModelKey;
}

export interface SessionStats {
  sessionStart: number;
  totalAnalyses: number;
  totalTokensSaved: number;
  totalCostSaved: number;
  totalRetriesAvoided: number;
  cacheHits: number;
  lowValueCount: number;
  /** Running list of prompt patterns for behavioral analysis */
  promptPatterns: PromptPattern[];
}

interface FeatureToggles {
  enableSemanticCache: boolean;
  enableFilePicker: boolean;
}

interface UniversalAIStore {
  jwtToken: string | null;
  isAuthenticated: boolean;
  setJwtToken: (token: string | null) => void;

  currentAnalysis: AnalysisResult | null;
  setCurrentAnalysis: (analysis: AnalysisResult | null) => void;

  workspaceFiles: WorkspaceFile[];
  setWorkspaceFiles: (files: WorkspaceFile[]) => void;
  toggleFileSelection: (filePath: string) => void;

  cache: Map<string, CacheEntry>;
  addToCache: (entry: CacheEntry) => void;
  findCachedResult: (query: string) => CacheEntry | undefined;
  clearCache: () => void;

  isLoading: boolean;
  setIsLoading: (loading: boolean) => void;
  error: string | null;
  setError: (error: string | null) => void;

  enableSemanticCache: boolean;
  enableFilePicker: boolean;
  showPrunedContext: boolean;
  setShowPrunedContext: (show: boolean) => void;
  setFeatureToggles: (toggles: Partial<FeatureToggles>) => void;

  apiBaseUrl: string;
  setApiBaseUrl: (url: string) => void;

  // ─── Phase 1 Slices ──────────────────────────────────────────────────────
  /** Sliding window of last 30 pipeline results for ROI Dashboard. */
  recentResults: PipelineROISummary[];
  addRecentResult: (r: PipelineROISummary) => void;

  /** Rolling 90-day efficiency history for AI Learning Timeline. */
  efficiencyHistory: EfficiencyHistoryEntry[];
  addEfficiencyHistory: (e: EfficiencyHistoryEntry) => void;

  /** Recent task success outcomes for Task Success Report. */
  taskSuccessHistory: TaskSuccessHistoryEntry[];
  addTaskSuccess: (t: TaskSuccessHistoryEntry) => void;

  // ─── ROI ENGINE ──────────────────────────────────────────────────────────
  currentROI: ROIMetrics | null;
  sessionStats: SessionStats;
  /** User-selected pricing model (synced from VS Code settings) */
  pricingModel: PricingModelKey;
  setPricingModel: (model: PricingModelKey) => void;

  /**
   * Record ROI from backend-authoritative roi_metrics.
   * Client NEVER computes money — all financial data comes from backend.
   */
  recordBackendROI: (backendROI: BackendROIMetrics, cacheHit: boolean) => ROIMetrics;

  /** Behavioral pattern insight: how the user actually works */
  getBehavioralInsight: () => string | null;
  /** Honest low-value message or power-user recognition */
  getSmartInsight: () => string | null;
  /** "You're losing money by not upgrading" trigger */
  getAlreadyProfitableMessage: () => string | null;
  /** "Simulated B2B Expansion" trigger */
  getEnterpriseUpsell: () => string | null;
  /** Prompt Coach tip */
  getPromptCoachTip: (originalPrompt: string) => string | null;
  /** Expense template generator */
  getExpenseReportTemplate: () => string;
  /** Upgrade CTA once value threshold is crossed */
  getUpgradeTrigger: () => string | null;

  resetSession: () => void;
  reset: () => void;
}

// ─── Backend ROI contract: shape returned by /analyze-prompt ──────────────────
// Client MUST NOT compute these values. Backend is the single source of truth.
export interface BackendROIMetrics {
  cost_saved_usd: number;
  tokens_saved: number;
  compression_pct: number;
  quality_delta: number;
  retries_avoided: number;
  actual_cost_usd?: number;
}

// ─── NOTE: estimateTokens, estimateCostSaved, estimateRetriesAvoided ──────────
// REMOVED: All ROI computation is now backend-authoritative.
// The client NEVER computes money. It ONLY displays backend values.
// See: domain/models.py::PromptSuggestionResult.roi_metrics
//      routers/prompts/_response.py::roi_metrics

const freshSession = (): SessionStats => ({
  sessionStart: Date.now(),
  totalAnalyses: 0,
  totalTokensSaved: 0,
  totalCostSaved: 0,
  totalRetriesAvoided: 0,
  cacheHits: 0,
  lowValueCount: 0,
  promptPatterns: [],
});

const initialState = {
  jwtToken: null,
  isAuthenticated: false,
  currentAnalysis: null,
  workspaceFiles: [],
  cache: new Map<string, CacheEntry>(),
  isLoading: false,
  error: null,
  enableSemanticCache: true,
  enableFilePicker: true,
  showPrunedContext: false,
  apiBaseUrl: 'http://127.0.0.1:8000',
  currentROI: null,
  sessionStats: freshSession(),
  pricingModel: DEFAULT_PRICING_MODEL as PricingModelKey,
  recentResults: [],
  efficiencyHistory: [],
  taskSuccessHistory: [],
};

export const useStore = create<UniversalAIStore>((set, get) => ({
  ...initialState,

  setJwtToken: (token) => set({ jwtToken: token, isAuthenticated: !!token }),
  setCurrentAnalysis: (analysis) => set({ currentAnalysis: analysis }),

  // ── Phase 1 slice actions ─────────────────────────────────────────────────
  addRecentResult: (r) =>
    set((state) => ({
      recentResults: [r, ...state.recentResults].slice(0, MAX_RECENT_RESULTS),
    })),

  addEfficiencyHistory: (e) =>
    set((state) => ({
      efficiencyHistory: [e, ...state.efficiencyHistory].slice(0, MAX_EFFICIENCY_HISTORY),
    })),

  addTaskSuccess: (t) =>
    set((state) => ({
      taskSuccessHistory: [t, ...state.taskSuccessHistory].slice(0, MAX_TASK_HISTORY),
    })),
  setWorkspaceFiles: (files) => set({ workspaceFiles: files }),

  toggleFileSelection: (filePath) =>
    set((state) => ({
      workspaceFiles: state.workspaceFiles.map((f) =>
        f.path === filePath ? { ...f, selected: !f.selected } : f
      ),
    })),

  addToCache: (entry) =>
    set((state) => {
      const newCache = new Map(state.cache);
      newCache.set(entry.query, entry);
      if (newCache.size > 200) {
        const firstKey = newCache.keys().next().value;
        if (firstKey !== undefined) { newCache.delete(firstKey); }
      }
      return { cache: newCache };
    }),

  // NOTE: This is an exact-string deduplication cache, NOT a semantic cache.
  // Semantic cache hits are handled server-side; this guard prevents redundant
  // API calls for byte-identical queries within the same session.
  findCachedResult: (query) => {
    const entry = get().cache.get(query);
    if (!entry) return undefined;
    // Purge stale entries to prevent split-brain with backend Redis cache
    if (Date.now() - entry.timestamp > LOCAL_CACHE_TTL_MS) {
      set((state) => {
        const next = new Map(state.cache);
        next.delete(query);
        return { cache: next };
      });
      return undefined;
    }
    return entry;
  },
  clearCache: () => set({ cache: new Map() }),
  setIsLoading: (loading) => set({ isLoading: loading }),
  setError: (error) => set({ error }),
  setShowPrunedContext: (show) => set({ showPrunedContext: show }),

  setFeatureToggles: (toggles) =>
    set((state) => ({
      enableSemanticCache: toggles.enableSemanticCache ?? state.enableSemanticCache,
      enableFilePicker: toggles.enableFilePicker ?? state.enableFilePicker,
    })),

  setApiBaseUrl: (url) => set({ apiBaseUrl: url }),
  setPricingModel: (model) => set({ pricingModel: model }),

  // ─── ROI ENGINE (Backend-Authoritative) ────────────────────────────────────
  // The client NEVER computes money. It receives roi_metrics from the backend
  // and accumulates session totals for display purposes only.

  recordBackendROI: (backendROI, cacheHit) => {
    const { pricingModel } = get();
    const tokensSaved = backendROI.tokens_saved ?? 0;
    const costSaved = backendROI.cost_saved_usd ?? 0;
    const compressionPct = backendROI.compression_pct ?? 0;
    const retriesAvoided = backendROI.retries_avoided ?? 0;
    const qualityDelta = backendROI.quality_delta ?? 0;

    // Token counts from backend (derive optimized from saved)
    // Guard: if compressionPct is 0 or invalid, fall back to tokensSaved as originalTokens.
    const originalTokens =
      tokensSaved > 0 && compressionPct > 0 && isFinite(compressionPct)
        ? Math.round(tokensSaved / (compressionPct / 100))
        : tokensSaved;
    const optimizedTokens = Math.max(0, originalTokens - tokensSaved);

    // Simulate "Team Cache Hit" FOMO engine: 30% chance on a cache hit
    const isTeamHit = cacheHit && Math.random() > 0.7;

    const roi: ROIMetrics = {
      cost_saved_usd: costSaved,
      compression_pct: compressionPct,
      tokens_saved: tokensSaved,
      retries_avoided: retriesAvoided,
      quality_delta: qualityDelta,
      cacheHit,
      isTeamHit,
      originalTokens,
      optimizedTokens,
      pricingModel,
    };

    const pattern: PromptPattern = {
      originalTokens,
      reductionPct: compressionPct,
      complexity: compressionPct > 30 ? 'advanced' : 'basic',
      cacheHit,
    };

    set((state) => {
      const isLowValue = compressionPct < 5 && !cacheHit;
      const patterns = [...state.sessionStats.promptPatterns, pattern].slice(-50);
      return {
        currentROI: roi,
        sessionStats: {
          ...state.sessionStats,
          totalAnalyses:       state.sessionStats.totalAnalyses + 1,
          totalTokensSaved:    state.sessionStats.totalTokensSaved + tokensSaved,
          totalCostSaved:      state.sessionStats.totalCostSaved + costSaved,
          totalRetriesAvoided: state.sessionStats.totalRetriesAvoided + retriesAvoided,
          cacheHits:           state.sessionStats.cacheHits + (cacheHit ? 1 : 0),
          lowValueCount:       state.sessionStats.lowValueCount + (isLowValue ? 1 : 0),
          promptPatterns:      patterns,
        },
      };
    });

    return roi;
  },

  // ─── BEHAVIORAL INSIGHT (how this specific user works) ───────────────────

  getBehavioralInsight: () => {
    const { sessionStats } = get();
    const patterns = sessionStats.promptPatterns;
    if (patterns.length < 3) { return null; }

    // Classify prompts by size
    const longPrompts  = patterns.filter(p => p.originalTokens > 500);
    const complexOnes  = patterns.filter(p => p.complexity === 'advanced' || p.complexity === 'expert');
    const cacheHits    = patterns.filter(p => p.cacheHit);

    const avgReduction = patterns.reduce((s, p) => s + p.reductionPct, 0) / patterns.length;

    if (longPrompts.length > patterns.length * 0.6) {
      const avgLongReduction = longPrompts.reduce((s, p) => s + p.reductionPct, 0) / longPrompts.length;
      return `Your biggest savings come from long context windows — averaging ${avgLongReduction.toFixed(0)}% reduction on prompts over 500 tokens.`;
    }

    if (cacheHits.length > patterns.length * 0.4) {
      return `${Math.round((cacheHits.length / patterns.length) * 100)}% of your requests hit the semantic cache — you're getting near-instant responses for repeated patterns.`;
    }

    if (complexOnes.length > patterns.length * 0.5) {
      return `You work with expert-level prompts. This is where token savings compound — each saved token at your tier multiplies across retries.`;
    }

    if (avgReduction > 35) {
      return `You're consistently achieving ${avgReduction.toFixed(0)}% token reduction — that's above average. Your prompts are well-structured for optimization.`;
    }

    return null;
  },

  // ─── SMART INSIGHT (honest low-value / power-user) ───────────────────────

  getSmartInsight: () => {
    const { sessionStats } = get();
    if (sessionStats.totalAnalyses < 3) { return null; }

    const lowRatio = sessionStats.lowValueCount / sessionStats.totalAnalyses;
    if (lowRatio > 0.6) {
      return `Your prompts are already quite efficient. Try using longer, more complex context windows to unlock bigger savings.`;
    }
    return null;
  },

  // ─── ALREADY PROFITABLE (the holy grail) ─────────────────────────────────

  getAlreadyProfitableMessage: () => {
    const { sessionStats } = get();
    if (sessionStats.totalAnalyses < 3) { return null; }

    const sessionHours = (Date.now() - sessionStats.sessionStart) / 3_600_000;
    const proRateThisSession = sessionHours * PRO_HOURLY_COST_USD;

    if (sessionStats.totalCostSaved >= proRateThisSession && sessionStats.totalCostSaved > 0.01) {
      const ratio = sessionStats.totalCostSaved / proRateThisSession;
      return `Universal AI Pro costs ₹${PLAN_COSTS_INR.pro}/mo (~$${PRO_MONTHLY_COST_USD.toFixed(2)}). In this session alone, you've already saved $${sessionStats.totalCostSaved.toFixed(2)} — ${ratio.toFixed(0)}× the equivalent session cost. Pro pays for itself.`;
    }
    return null;
  },

  // ─── ENTERPRISE UPSELL (Simulated B2B Expansion) ─────────────────────────

  getEnterpriseUpsell: () => {
    const { sessionStats } = get();
    // Trigger when a solo developer is highly successful
    if (sessionStats.totalCostSaved >= 10.00) {
      const teamSavings = sessionStats.totalCostSaved * 20; // estimate for a 20-person team
      return `You've personally saved $${sessionStats.totalCostSaved.toFixed(2)}. If your 20-person engineering team used this, your company would save ~$${teamSavings.toFixed(0)} this month.\n\n*Estimated based on your usage pattern.`;
    }
    return null;
  },

  // ─── EXPENSE IT (Frictionless Buying) ────────────────────────────────────
  
  getExpenseReportTemplate: () => {
    const { sessionStats } = get();
    return `Hi [Manager],\n\nI've been using Universal AI to optimize our LLM prompts. In this session alone, it reduced our API costs by $${sessionStats.totalCostSaved.toFixed(2)} and saved me waiting on ${sessionStats.totalRetriesAvoided} retries.\n\nI'd like to expense the ₹${PLAN_COSTS_INR.pro}/mo Pro plan (~$${PRO_MONTHLY_COST_USD.toFixed(2)}/mo), which will yield an immediate positive ROI for the company.\n\nBest,\n[Your Name]`;
  },

  // ─── PROMPT COACH (Skill Retention) ──────────────────────────────────────
  
  getPromptCoachTip: (originalPrompt: string) => {
    const lower = originalPrompt.toLowerCase();
    if (lower.includes('please') || lower.includes('could you') || lower.includes('would you mind')) {
      return `Insight: You used polite filler (e.g., "Please", "Could you"). We stripped this for you, but writing more direct prompts will save you tokens inherently.`;
    }
    if (lower.length > 2000 && !lower.includes('```')) {
      return `Insight: You have a very long prompt with no code blocks. Structuring your context with markdown blockquotes or XML tags helps the LLM parse it faster with fewer retries.`;
    }
    if (lower.split(' ').length < 10) {
      return `Insight: Extremely short prompts often lack context, leading to hallucinations and retries. We enhanced it, but try providing "Persona + Task + Format" upfront.`;
    }
    return null;
  },

  // ─── UPGRADE TRIGGER (value threshold CTA) ───────────────────────────────

  getUpgradeTrigger: () => {
    const { sessionStats, pricingModel } = get();
    const modelLabel = PRICING_MODELS[pricingModel]?.label ?? pricingModel;

    if (sessionStats.totalCostSaved >= 5.00) {
      return `You've saved $${sessionStats.totalCostSaved.toFixed(2)} on ${modelLabel} this session → Upgrade to Pro for ₹${PLAN_COSTS_INR.pro}/mo`;
    }
    if (sessionStats.totalAnalyses >= 10 && sessionStats.totalCostSaved >= 1.00) {
      return `${sessionStats.totalAnalyses} analyses, $${sessionStats.totalCostSaved.toFixed(2)} saved on ${modelLabel} → Unlock Pro (₹${PLAN_COSTS_INR.pro}/mo) for advanced models`;
    }
    return null;
  },

  resetSession: () => set({ sessionStats: freshSession(), currentROI: null }),
  reset: () => set({ ...initialState, cache: new Map(), sessionStats: freshSession() }),
}));
