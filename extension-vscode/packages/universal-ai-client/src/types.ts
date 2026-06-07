export interface AnalyzePromptRequest {
  prompt: string;
  workspace_files?: string[];
  bypass_cache?: boolean;
  raw_context?: {
    files?: Record<string, string>;
    estimated_tokens?: number;
    compression_ratio?: number;
    chars_removed?: number;
    source_client?: string;
  };
}

export interface AnalyzePromptResponse {
  id: string;
  request_id: string;
  trace_id: string;
  original_prompt: string;
  optimized_prompt: string;
  selected_model: string;
  selected_provider: string;
  routing_tier: string;
  tokens_saved: number;
  precision_metric: number;
  complexity: string;
  pruned_context: string[];
  analysis_stages: Record<string, string>;
  token_usage: Record<string, number>;
  cost: Record<string, number>;
  analysis: Record<string, unknown>;
  roi_metrics?: Record<string, number>;

  // Routing explainability fields (optional — backend may not send all)
  eqs_score?:         number;
  eqs_confidence?:    'low' | 'medium' | 'high';
  escalated?:         boolean;
  escalation_reason?: string;
  escalated_from?:    string;
  alternatives?:      RoutingAlternative[];
  routing_reason?:    string;
}

/** One alternative routing option compared to the selected model */
export interface RoutingAlternative {
  model:            string;
  provider:         string;
  /** Cost difference vs selected model (negative = cheaper) */
  cost_delta_usd:   number;
  /** Quality score difference vs selected (-1 to +1) */
  quality_delta:    number;
  /** Latency difference vs selected in ms (negative = faster) */
  latency_delta_ms: number;
  /** Human-readable trade-off label e.g. "↓$0.002 cheaper, ↓Q" */
  tradeoff_label?:  string;
}

/** Full routing decision explanation — backend-authoritative */
export interface RoutingDecision {
  // Model selection
  selected_model:     string;
  selected_provider:  string;
  routing_tier:       string;     // 'fast' | 'balanced' | 'quality'
  routing_reason:     string;     // Plain-English explanation

  // Execution Quality Score
  eqs_score:          number;     // 0–100
  eqs_confidence:     'low' | 'medium' | 'high';

  // Escalation
  escalated:          boolean;
  escalation_reason?: string;
  escalated_from?:    string;     // Original model before escalation

  // Cache
  cache_hit:          boolean;
  cache_type?:        'semantic' | 'exact' | 'team';
  cache_similarity?:  number;     // 0–1, for semantic hits

  // Performance metrics
  latency_ms:         number;
  tokens_in:          number;
  tokens_out:         number;
  cost_saved_usd:     number;
  compression_pct:    number;

  // Provider alternatives
  alternatives:       RoutingAlternative[];
}

export interface WorkspaceContextResponse {
  files: Array<{ path: string; name: string; size: number }>;
  total_files: number;
}

export interface EmbeddingsCacheRequest {
  query: string;
  workspace_files?: string[];
}

export interface EmbeddingsCacheResponse {
  cached: boolean;
  result?: AnalyzePromptResponse;
}
