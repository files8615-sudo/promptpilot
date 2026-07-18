/**
 * pipeline/ContextEngine.ts
 * ──────────────────────────
 * Context Budget Planner — dynamically allocates a token budget across
 * ranked candidate files from the Repository Graph.
 *
 * Key design:
 *   - Each file receives a token budget proportional to its relevance score
 *   - Files that exceed their slot get compressed (not dropped)
 *   - Threshold files go into "referenced only" (dependency graph entry)
 *   - Returns FULL context package with budget plan + reasoning
 */
import type { FileNode } from './RepositoryIntelligence';
import type { IntentManifest } from './IntentEngine';

export type SelectionStatus = 'FULL' | 'COMPRESSED' | 'SIGNATURES_ONLY' | 'REFERENCED';

export interface ContextFile {
  node: FileNode;
  status: SelectionStatus;
  allocatedTokens: number;    // how many tokens budgeted for this file
  actualTokens: number;       // actual tokens after content selection
  selectionReason: string;
  selectionConfidence: number;  // 0-100
}

export interface ContextPlan {
  files: ContextFile[];
  totalTokens: number;
  budget: number;
  referencedFiles: string[];   // files mentioned but not included
  skippedFiles: number;
  reductionPercent: number;    // vs. including everything
  totalRepositoryTokens: number;
}

export interface ContextEngineConfig {
  /** Total token budget for context (default 8000) */
  tokenBudget: number;
  /** Minimum relevance score to consider a file (default 0.25) */
  relevanceThreshold: number;
  /** Minimum relevance for reference-only inclusion (default 0.10) */
  referenceThreshold: number;
  /** Max files to include fully/compressed (default 20) */
  maxFiles: number;
}

const DEFAULT_CONFIG: ContextEngineConfig = {
  tokenBudget: 8000,
  relevanceThreshold: 0.25,
  referenceThreshold: 0.10,
  maxFiles: 20,
};

export class ContextEngine {
  private _config: ContextEngineConfig;

  constructor(config: Partial<ContextEngineConfig> = {}) {
    this._config = { ...DEFAULT_CONFIG, ...config };
  }

  /**
   * Plan the context allocation given ranked candidates from RepositoryIntelligence.
   * Returns a ContextPlan describing which files get how many tokens and why.
   */
  plan(rankedFiles: FileNode[], intent: IntentManifest): ContextPlan {
    const { tokenBudget, relevanceThreshold, referenceThreshold, maxFiles } = this._config;

    // Total repository token estimate
    const totalRepositoryTokens = rankedFiles.reduce((sum, f) => sum + f.tokenEstimate, 0);

    // Partition candidates
    const candidates = rankedFiles.filter((f) => f.relevanceScore >= relevanceThreshold).slice(0, maxFiles);
    const referenced = rankedFiles.filter((f) => f.relevanceScore >= referenceThreshold && f.relevanceScore < relevanceThreshold);
    const skipped = rankedFiles.length - candidates.length - referenced.length;

    // Compute proportional token budgets
    const totalScore = candidates.reduce((s, f) => s + f.relevanceScore, 0) || 1;

    const contextFiles: ContextFile[] = [];
    let remaining = tokenBudget;

    // Force-include: active file always gets first priority
    const forcedFirst = intent.entities.length > 0
      ? candidates.filter((f) => intent.entities.some((e) => f.path.toLowerCase().includes(e.toLowerCase())))
      : [];
    const rest = candidates.filter((f) => !forcedFirst.includes(f));
    const ordered = [...forcedFirst, ...rest];

    for (const file of ordered) {
      if (remaining <= 0) { break; }

      // Proportional allocation weighted by relevance
      const proportion = file.relevanceScore / totalScore;
      const proportionalAlloc = Math.floor(tokenBudget * proportion);
      const allocated = Math.min(proportionalAlloc, remaining, file.tokenEstimate);

      let status: SelectionStatus;
      if (allocated >= file.tokenEstimate) {
        status = 'FULL';
      } else if (allocated >= file.tokenEstimate * 0.5) {
        status = 'COMPRESSED';
      } else if (allocated >= 200) {
        status = 'SIGNATURES_ONLY';
      } else {
        status = 'REFERENCED';
      }

      const actualTokens = status === 'FULL' ? file.tokenEstimate
        : status === 'COMPRESSED' ? Math.floor(file.tokenEstimate * 0.35)
        : status === 'SIGNATURES_ONLY' ? Math.floor(file.tokenEstimate * 0.10)
        : 50;

      contextFiles.push({
        node: file,
        status,
        allocatedTokens: allocated,
        actualTokens,
        selectionReason: file.selectionReason ?? 'Relevant to task context',
        selectionConfidence: file.selectionConfidence ?? Math.round(file.relevanceScore * 100),
      });

      remaining -= actualTokens;
    }

    const totalTokens = contextFiles.reduce((s, f) => s + f.actualTokens, 0);

    return {
      files: contextFiles,
      totalTokens,
      budget: tokenBudget,
      referencedFiles: referenced.map((f) => f.path),
      skippedFiles: skipped,
      reductionPercent: totalRepositoryTokens > 0
        ? Math.round((1 - totalTokens / totalRepositoryTokens) * 100)
        : 0,
      totalRepositoryTokens,
    };
  }

  updateConfig(config: Partial<ContextEngineConfig>): void {
    this._config = { ...this._config, ...config };
  }

  getConfig(): ContextEngineConfig { return { ...this._config }; }
}

/** Singleton */
export const contextEngine = new ContextEngine();
