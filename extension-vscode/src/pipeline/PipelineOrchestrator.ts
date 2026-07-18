/**
 * pipeline/PipelineOrchestrator.ts
 * ──────────────────────────────────
 * PromptPilot Intelligence Pipeline — Parallel Wave Architecture
 *
 * Developer-facing result shape:
 *   result.developerResult.savings   — did it save me money?
 *   result.developerResult.compiled  — what should I send to Claude?
 *   result.developerResult.trust     — is it safe?
 *   result._internal.profile         — per-wave timing + engine health
 *
 * All cross-cutting concerns (timeouts, cancellation, caching, profiling)
 * are handled by PipelineScheduler — engines themselves stay simple.
 *
 * Wave structure:
 *   Wave 1  — 6 independent signals (all parallel, t=0)
 *   Wave 2  — DependencyIntelligence (needs activeFilePath)
 *   Wave 3  — Intent → Cache → ContextEngine (serial dependency)
 *   Wave 4  — 7 optimization engines (all parallel)
 *   Wave 5  — SecurityScanner + PolicyEngine (parallel)
 *   Wave 6  — Fire-and-forget background (never blocks result)
 */

// ── Shared utilities ───────────────────────────────────────────────────────────
import { logStructured } from '../utils/logger';
import type { PricingModelKey } from '../store';
import type { CompressionMode } from './ContextCompressor';
import { pipelineScheduler, type PipelineProfile } from './PipelineScheduler';

// ── Wave 1 — Independent signals ──────────────────────────────────────────────
import { workspaceIntelligence, type WorkspaceLayer }    from './WorkspaceIntelligence';
import { architectureIntelligence, type ArchStyle }      from './ArchitectureIntelligence';
import { repositoryMemory }                              from './RepositoryMemory';
import { gitIntelligence }                               from './GitIntelligence';
import { terminalIntelligence }                          from './TerminalIntelligence';
import { contextAutoCapture }                            from './ContextAutoCapture';
import { knowledgeEngine }                               from './KnowledgeEngine';
import { diagnosticsEngine }                             from './DiagnosticsEngine';
import { autoLearning }                                  from './AutoLearning';
import { liveTokenMeter }                                from './LiveTokenMeter';

// ── Wave 2 ────────────────────────────────────────────────────────────────────
import { dependencyIntelligence }                        from './DependencyIntelligence';

// ── Wave 3 ────────────────────────────────────────────────────────────────────
import { intentEngine, type IntentManifest }             from './IntentEngine';
import { promptMemory }                                  from './PromptMemory';
import { sessionCompression, type ChatMessage }          from './SessionCompression';
import { repositoryIntelligence }                        from './RepositoryIntelligence';
import { contextEngine, type ContextPlan }               from './ContextEngine';
import { contextCache }                                  from './ContextCache';

// ── Wave 4 — Optimization ─────────────────────────────────────────────────────
import { promptCompiler, type CompiledPrompt }           from './PromptCompiler';
import { aiScoreEngine, type Scorecard }                 from './AIScoreEngine';
import { costIntelligence, type CostIntelligenceResult } from './CostIntelligence';
import { tokenSimulator, type TokenSimulationResult }    from './TokenSimulator';
import { modelRouter, type ModelRecommendation }         from './ModelRouter';
import { aiBenchmark, type ModelBenchmarkDetails }       from './AiBenchmark';
import { qualityBenchmark }                              from './QualityBenchmark';
import { confidenceEngine, type ConfidenceScore }        from './ConfidenceEngine';
import { optimizationExplainer, type ExplainedOptimization } from './OptimizationExplainer';
import { aiToolAdapter, type AiToolKey }                 from './AiToolAdapter';

// ── Wave 5 — Trust ────────────────────────────────────────────────────────────
import { securityScanner, type SecurityScannerResult }   from './SecurityScanner';
import { policyEngine, type PolicyCheckResult }          from './PolicyEngine';

// ── Wave 6 — Background ───────────────────────────────────────────────────────
import { spendTracker }                                  from './SpendTracker';
import { contextReplay }                                 from './ContextReplay';
import { analytics }                                     from './Analytics';

// ── Phase 1 — Efficiency Score + Store ───────────────────────────────────
import { computeEfficiencyScore, type EfficiencyScoreResult } from './EfficiencyScoreEngine';
import { panelDataBridge }                                    from '../services/PanelDataBridge';
import { useStore, type PipelineROISummary, type EfficiencyHistoryEntry } from '../store';

// ─────────────────────────────────────────────────────────────────────────────
//  Public types
// ─────────────────────────────────────────────────────────────────────────────

export interface PipelineRequest {
  rawPrompt:        string;
  activeFile?:      string;
  tokenBudget?:     number;
  compressionMode?: CompressionMode;
  modelPreference?: PricingModelKey;
  pricingModel?:    PricingModelKey;
  replayId?:        string;
  targetAiTool?:    AiToolKey;
  chatHistory?:     ChatMessage[];
}

export interface DeveloperResult {
  savings: {
    tokensBefore:   number;
    tokensAfter:    number;
    percentReduced: number;
    moneySavedUsd:  number;
    costAfterUsd:   number;
    explanation:    ExplainedOptimization;
    benchmarks:     ModelBenchmarkDetails[];
  };
  compiled: {
    systemPrompt:    string;
    userPrompt:      string;
    estimatedTokens: number;
    simulation:      TokenSimulationResult;
    recommendation:  ModelRecommendation;
    confidence:      ConfidenceScore;
    scorecard:       Scorecard;
  };
  trust: {
    securityPassed: boolean;
    policyPassed:   boolean;
    securityScan:   SecurityScannerResult;
    policyCheck:    PolicyCheckResult;
    alerts:         string[];
  };
}

export interface PipelineResult {
  traceId:         string;
  developerResult: DeveloperResult;
  _internal: {
    intent:            IntentManifest;
    contextPlan:       ContextPlan;
    compiledPrompt:    CompiledPrompt;
    costEstimate:      CostIntelligenceResult;
    totalLatencyMs:    number;
    workspaceLayers:   WorkspaceLayer[];
    architectureStyle: ArchStyle;
    dependencyRipple:  string[];
    repoMemoryBlock:   string;
    profile:           PipelineProfile;     // ← per-wave timing + engine health
    optimizationDiff: {
      beforeFilesCount: number;
      includedCount:    number;
      compressedCount:  number;
      referencedCount:  number;
    };
  };
  /** Set when confidence gating stops the pipeline early */
  lowConfidence?: {
    confidencePercent: number;
    message:           string;
  };
  /** AI Efficiency Score™ computed from this run's outputs */
  efficiencyScore: EfficiencyScoreResult;
  error?: string;
}

// ─────────────────────────────────────────────────────────────────────────────

let _traceCounter = 0;
const newTraceId = (): string => `pp-${Date.now()}-${++_traceCounter}`;

/** Simple djb2 hash for incremental cache keys */
const hash = (s: string): string => {
  let h = 5381;
  for (let i = 0; i < s.length; i++) { h = (h * 33) ^ s.charCodeAt(i); }
  return (h >>> 0).toString(36);
};

/** Confidence gate threshold — below this, return early with a user message */
const CONFIDENCE_GATE_PCT = 38;

// ─────────────────────────────────────────────────────────────────────────────

export class PipelineOrchestrator {
  async run(req: PipelineRequest): Promise<PipelineResult> {
    const traceId = newTraceId();
    const t0      = Date.now();

    // ── Cancel any previous in-flight run, get fresh AbortSignal ─────────────
    const signal = pipelineScheduler.beginRun();

    logStructured('info', 'pipeline', 'run started', { traceId, prompt: req.rawPrompt.slice(0, 80) });

    const pricingModel: PricingModelKey = req.pricingModel ?? req.modelPreference ?? 'claude-sonnet';

    // ── Build incremental cache keys for stateless engines ───────────────────
    // Keys capture what each engine depends on. If inputs haven't changed,
    // the scheduler returns the cached result immediately.
    const wsKey   = hash('workspace');
    const archKey = hash('arch');
    const gitKey  = hash('git');
    const knowKey = hash(`know:${req.activeFile ?? ''}`);

    // ══════════════════════════════════════════════════════════════════════════
    //  WAVE 1 — 6 independent signals, all fire simultaneously
    //  Timeout + cancellation + incremental cache handled by scheduler.
    // ══════════════════════════════════════════════════════════════════════════

    const { results: w1 } = await pipelineScheduler.runWave(1, 'Independent signals', {
      topology: {
        engine:   'WorkspaceIntelligence',
        fn:       () => workspaceIntelligence.analyze(),
        fallback: { layers: [] as WorkspaceLayer[] },
        cacheKey: wsKey,
      },
      archProfile: {
        engine:   'ArchitectureIntelligence',
        fn:       () => architectureIntelligence.analyze(),
        fallback: { style: 'UNKNOWN' as ArchStyle, confidence: 0, conventions: [], promptConstraint: '' },
        cacheKey: archKey,
      },
      gitInfo: {
        engine:   'GitIntelligence',
        fn:       () => gitIntelligence.getGitInfo(),
        fallback: { branchName: '', changedFiles: [], inferredIssueNumber: null },
        cacheKey: gitKey,
      },
      termInfo: {
        engine:   'TerminalIntelligence',
        fn:       () => terminalIntelligence.captureRecentFailures(),
        // Terminal is always fresh — no cache key
        fallback: null,
      },
      autoCap: {
        engine:   'ContextAutoCapture',
        fn:       () => contextAutoCapture.capture(),
        fallback: { activeFilePath: req.activeFile ?? '', language: 'unknown', selection: '' },
      },
      localConventions: {
        engine:   'KnowledgeEngine',
        fn:       () => knowledgeEngine.getGuidelines(),
        fallback: '',
        cacheKey: knowKey,
      },
    }, signal);

    // Synchronous — zero latency, no await needed
    const activeErrors    = diagnosticsEngine.getDiagnostics();
    const repoMemoryBlock = repositoryMemory.buildPromptBlock();
    const userPrefs       = autoLearning.getPreferences();

    const compressedHistory = req.chatHistory
      ? sessionCompression.compress(req.chatHistory, 4_000) : [];
    const historyBlock = compressedHistory
      .filter(m => m.role !== 'system')
      .map(m => `[${m.role}] ${m.content}`)
      .join('\n');

    // ══════════════════════════════════════════════════════════════════════════
    //  WAVE 2 — Dependency ripple (needs activeFilePath from Wave 1)
    // ══════════════════════════════════════════════════════════════════════════

    const activeFilePath = req.activeFile ?? w1.autoCap.activeFilePath;
    const depKey = hash(`dep:${activeFilePath}`);

    const { results: w2 } = await pipelineScheduler.runWave(2, 'Dependency ripple', {
      depSnap: {
        engine:   'DependencyIntelligence',
        fn:       () => activeFilePath
                    ? dependencyIntelligence.findDependents(activeFilePath)
                    : Promise.resolve(null),
        fallback: null,
        cacheKey: activeFilePath ? depKey : undefined,
      },
    }, signal);

    // ── Merge all signals into the augmented prompt ───────────────────────────

    let augmentedPrompt = req.rawPrompt;
    const { archProfile, gitInfo, termInfo } = w1;

    if (archProfile.promptConstraint) {
      augmentedPrompt += `\n[Architecture Constraint]\n${archProfile.promptConstraint}`;
    }
    if (repoMemoryBlock) { augmentedPrompt += `\n${repoMemoryBlock}`; }
    if (gitInfo.branchName) {
      augmentedPrompt +=
        `\n[Git] Branch: ${gitInfo.branchName}` +
        (gitInfo.inferredIssueNumber ? ` · Issue #${gitInfo.inferredIssueNumber}` : '') +
        (gitInfo.changedFiles.length  ? ` · Changed: ${gitInfo.changedFiles.slice(0, 4).join(', ')}` : '');
    }
    if (termInfo?.errorMessage) {
      augmentedPrompt +=
        `\n[Terminal] ${termInfo.failingTestName}: ${termInfo.errorMessage}\n${termInfo.stackTrace ?? ''}`;
    }
    if (activeErrors.length > 0) {
      augmentedPrompt +=
        '\n[Errors]\n' + activeErrors.map(e => `• ${e.filePath}:${e.line} — ${e.message}`).join('\n');
    }
    if (w2.depSnap?.promptBlock) { augmentedPrompt += `\n${w2.depSnap.promptBlock}`; }
    if (historyBlock)             { augmentedPrompt += `\n[Prior Session]\n${historyBlock}`; }

    liveTokenMeter.update(augmentedPrompt, 0);

    // ══════════════════════════════════════════════════════════════════════════
    //  WAVE 3 — Intent → Cache check → Context planning (serial dependency)
    // ══════════════════════════════════════════════════════════════════════════

    let intent = intentEngine.classify(augmentedPrompt);

    let contextPlan: ContextPlan | null = null;
    const cachedRun = contextCache.findSimilar(augmentedPrompt, intent);
    if (cachedRun && !req.replayId) {
      contextPlan = cachedRun.contextPlan;
      intent      = cachedRun.intent;
    }

    if (!contextPlan) {
      const budget = req.tokenBudget ?? (userPrefs.preferredCompressionLevel === 0 ? 15_000 : 8_000);
      contextEngine.updateConfig({ tokenBudget: budget });
      const rankedFiles = repositoryIntelligence.getRankedFiles(intent, activeFilePath);
      contextPlan = contextEngine.plan(rankedFiles, intent);
    }

    // ── Confidence gating ─────────────────────────────────────────────────────
    // Compute confidence early. If it's too low, tell the developer
    // "I need more context" instead of sending a low-quality prompt.

    const earlyConfidence = confidenceEngine.calculate(intent, contextPlan);
    if (earlyConfidence.confidencePercent < CONFIDENCE_GATE_PCT) {
      const totalLatencyMs = Date.now() - t0;
      const profile = pipelineScheduler.buildProfile(traceId, totalLatencyMs, signal.aborted);

      logStructured('warn', 'pipeline', 'confidence gate triggered', {
        traceId, confidencePct: earlyConfidence.confidencePercent,
      });

      return {
        traceId,
        developerResult: _emptyDeveloperResult(),
        _internal: {
          intent, contextPlan,
          compiledPrompt:    { systemPrompt: '', userPrompt: '', estimatedInputTokens: 0 } as CompiledPrompt,
          costEstimate:      _zeroCost(),
          totalLatencyMs,
          workspaceLayers:   w1.topology.layers,
          architectureStyle: w1.archProfile.style,
          dependencyRipple:  w2.depSnap?.dependents?.map((d: { path: string }) => d.path) ?? [],
          repoMemoryBlock,
          profile,
          optimizationDiff:  { beforeFilesCount: 0, includedCount: 0, compressedCount: 0, referencedCount: 0 },
        },
        lowConfidence: {
          confidencePercent: earlyConfidence.confidencePercent,
          message: `PromptPilot needs more context (${earlyConfidence.confidencePercent}% confidence). ` +
                   `Open the relevant files or add more detail to your prompt.`,
        },
        efficiencyScore: { score: 0, grade: 'F' as const, breakdown: { taskSuccess: 0, contextQuality: 0, costEfficiency: 0, securitySafety: 0, modelSelection: 0 }, tip: '' },
      };
    }

    // ══════════════════════════════════════════════════════════════════════════
    //  WAVE 4 — All optimization computations fire simultaneously
    //  PromptCompiler runs first (synchronous) — others need estimatedInputTokens.
    // ══════════════════════════════════════════════════════════════════════════

    const selectedLevel  = req.compressionMode === 'SAVINGS'  ? 3
                         : req.compressionMode === 'ACCURACY' ? 1 : 2;

    const compiledPromptRaw = promptCompiler.compile(
      augmentedPrompt + w1.localConventions, intent, contextPlan
    );
    const adapted = aiToolAdapter.adapt(
      compiledPromptRaw.systemPrompt, compiledPromptRaw.userPrompt,
      req.targetAiTool ?? 'CLAUDE_CODE'
    );
    compiledPromptRaw.systemPrompt = adapted.systemPrompt;
    compiledPromptRaw.userPrompt   = adapted.userPrompt;

    const totalRepoTokens = contextPlan.totalRepositoryTokens || 10_000;
    const estimatedTokens = compiledPromptRaw.estimatedInputTokens;
    const confFraction    = earlyConfidence.confidencePercent / 100;
    const qbPct           = qualityBenchmark.evaluate(selectedLevel, intent.type).semanticPreservationPercent;

    const { results: w4 } = await pipelineScheduler.runWave(4, 'Optimization', {
      costEstimate: {
        engine:   'CostIntelligence',
        fn:       () => Promise.resolve(costIntelligence.estimate(totalRepoTokens, estimatedTokens, intent.type, pricingModel, confFraction)),
        fallback: _zeroCost(),
      },
      tokenSim: {
        engine:   'TokenSimulator',
        fn:       () => Promise.resolve(tokenSimulator.simulate(totalRepoTokens, estimatedTokens, intent.type, pricingModel, qbPct)),
        fallback: { originalTokens: 0, compressedTokens: 0, predictedInputTokens: 0, predictedOutputTokens: 0, predictedLatencySeconds: 0, predictedCostUsd: 0, confidencePercent: 0 } as TokenSimulationResult,
      },
      modelRec: {
        engine:   'ModelRouter',
        fn:       () => Promise.resolve(modelRouter.recommend(intent, estimatedTokens, req.modelPreference)),
        fallback: { recommended: 'claude-sonnet' as PricingModelKey, displayName: 'Claude Sonnet', complexityScore: 0.5, reasoning: '', alternatives: [], estimatedQuality: 80 },
      },
      scorecard: {
        engine:   'AIScoreEngine',
        fn:       () => Promise.resolve(aiScoreEngine.calculateScore(augmentedPrompt)),
        fallback: { scorePercent: 50, issues: [], optimizationNotes: [] } as Scorecard,
      },
      benchmarks: {
        engine:   'AiBenchmark',
        fn:       () => Promise.resolve(aiBenchmark.benchmark(estimatedTokens, 1_500)),
        fallback: [] as ModelBenchmarkDetails[],
      },
      confidenceScore: {
        engine:   'ConfidenceEngine',
        fn:       () => Promise.resolve(confidenceEngine.calculate(intent, contextPlan!)),
        fallback: earlyConfidence,
      },
    }, signal);

    const optimizationExplanation = optimizationExplainer.explain(
      contextPlan, totalRepoTokens, estimatedTokens,
      w4.costEstimate.savings.costUsd, intent.type
    );

    // ══════════════════════════════════════════════════════════════════════════
    //  WAVE 5 — Security + Policy fire simultaneously
    // ══════════════════════════════════════════════════════════════════════════

    const { results: w5 } = await pipelineScheduler.runWave(5, 'Trust', {
      securityScan: {
        engine:   'SecurityScanner',
        fn:       () => securityScanner.scan(augmentedPrompt),
        fallback: { secure: true, blockedCount: 0, warnings: [] } as SecurityScannerResult,
      },
      policyCheck: {
        engine:   'PolicyEngine',
        fn:       () => Promise.resolve(policyEngine.check(augmentedPrompt)),
        fallback: { passed: true, violations: [] } as PolicyCheckResult,
      },
    }, signal);

    const alerts: string[] = [];
    if (!w5.securityScan.secure) { alerts.push(`🔐 Security: ${w5.securityScan.warnings.join(', ')}`); }
    if (!w5.policyCheck.passed)  { alerts.push(`📋 Policy: ${w5.policyCheck.violations.map((v: { ruleName: string }) => v.ruleName).join(', ')}`); }

    // ══════════════════════════════════════════════════════════════════════════
    //  WAVE 6 — Fire-and-forget background (never blocks result)
    // ══════════════════════════════════════════════════════════════════════════

    const totalLatencyMs = Date.now() - t0;
    const profile        = pipelineScheduler.buildProfile(traceId, totalLatencyMs, signal.aborted);

    void Promise.all([
      spendTracker.recordSpend(w4.costEstimate.optimized.costUsd),
      contextReplay.record(`${intent.type} · ${intent.domain ?? 'General'}`, req.rawPrompt, pricingModel, contextPlan),
      promptMemory.save(req.rawPrompt, w4.modelRec.recommended, w4.costEstimate.savings.tokensAbsolute),
      (async () => {
        contextCache.set(req.rawPrompt, intent, contextPlan!);
        if (activeFilePath) { await repositoryMemory.recordModuleAccess(activeFilePath); }
        if (w1.archProfile.style !== 'UNKNOWN' && w1.archProfile.confidence >= 30) {
          await repositoryMemory.rememberArchitecture(w1.archProfile.style, w1.archProfile.conventions);
        }
      })(),
    ]);

    analytics.logRun({
      traceId,
      intentType:       intent.type,
      latencyMs:        totalLatencyMs,
      originalTokens:   totalRepoTokens,
      optimizedTokens:  estimatedTokens,
      reductionPercent: w4.costEstimate.savings.tokenPercent,
      costSavedUsd:     w4.costEstimate.savings.costUsd,
    });

    // ── Diff counts ───────────────────────────────────────────────────────────
    const beforeFilesCount = repositoryIntelligence.getFileCount();
    const includedCount    = contextPlan.files.filter(f => f.status === 'FULL').length;
    const compressedCount  = contextPlan.files.filter(f => f.status === 'COMPRESSED' || f.status === 'SIGNATURES_ONLY').length;
    const referencedCount  = contextPlan.files.filter(f => f.status === 'REFERENCED').length;

    logStructured('info', 'pipeline', 'run complete', {
      traceId, latencyMs: totalLatencyMs,
      savedPercent: w4.costEstimate.savings.tokenPercent,
      timedOut: profile.timedOut,
      fromCache: profile.fromCache,
    });

    return {
      traceId,
      developerResult: {
        savings: {
          tokensBefore:   totalRepoTokens,
          tokensAfter:    estimatedTokens,
          percentReduced: w4.costEstimate.savings.tokenPercent,
          moneySavedUsd:  w4.costEstimate.savings.costUsd,
          costAfterUsd:   w4.costEstimate.optimized.costUsd,
          explanation:    optimizationExplanation,
          benchmarks:     w4.benchmarks,
        },
        compiled: {
          systemPrompt:    compiledPromptRaw.systemPrompt,
          userPrompt:      compiledPromptRaw.userPrompt,
          estimatedTokens: estimatedTokens,
          simulation:      w4.tokenSim,
          recommendation:  w4.modelRec,
          confidence:      w4.confidenceScore,
          scorecard:       w4.scorecard,
        },
        trust: {
          securityPassed: w5.securityScan.secure,
          policyPassed:   w5.policyCheck.passed,
          securityScan:   w5.securityScan,
          policyCheck:    w5.policyCheck,
          alerts,
        },
      },
      _internal: {
        intent,
        contextPlan,
        compiledPrompt:    compiledPromptRaw,
        costEstimate:      w4.costEstimate,
        totalLatencyMs,
        workspaceLayers:   w1.topology.layers,
        architectureStyle: w1.archProfile.style,
        dependencyRipple:  w2.depSnap?.dependents?.map((d: { path: string }) => d.path) ?? [],
        repoMemoryBlock,
        profile,
        optimizationDiff: { beforeFilesCount, includedCount, compressedCount, referencedCount },
      },
      efficiencyScore: { score: 0, grade: 'F' as const, breakdown: { taskSuccess: 0, contextQuality: 0, costEfficiency: 0, securitySafety: 0, modelSelection: 0 }, tip: '' },
    };

    // ── Phase 1: compute Efficiency Score™ + persist to store ───────────
    const tokenReductionPct = w4.costEstimate.savings.tokenPercent;
    const efficiencyScore   = computeEfficiencyScore({
      taskSuccessPct:    70,        // conservative default — TaskSuccessMonitor updates this
      tokenReductionPct,
      costGrade:         w4.costEstimate.grade,
      securityPassed:    w5.securityScan.secure && w5.policyCheck.passed,
      modelFit:          true,      // ModelRouter recommendation always used at this point
    });

    const store     = useStore.getState();
    const roiSummary: PipelineROISummary = {
      traceId,
      ts:                Date.now(),
      tokensBefore:      totalRepoTokens,
      tokensAfter:       estimatedTokens,
      tokenReductionPct,
      costBeforeUsd:     w4.costEstimate.original.costUsd,
      costAfterUsd:      w4.costEstimate.optimized.costUsd,
      costSavedUsd:      w4.costEstimate.savings.costUsd,
      grade:             efficiencyScore.grade,
      efficiencyScore:   efficiencyScore.score,
      model:             w4.modelRec.recommended,
    };
    store.addRecentResult(roiSummary);

    const historyEntry: EfficiencyHistoryEntry = {
      ts:    Date.now(),
      score: efficiencyScore.score,
      grade: efficiencyScore.grade,
    };
    store.addEfficiencyHistory(historyEntry);

    // Build the typed result then return with score attached
    const finalResult: Omit<PipelineResult, 'efficiencyScore'> = {
      traceId,
      developerResult: {
        savings: {
          tokensBefore:   totalRepoTokens,
          tokensAfter:    estimatedTokens,
          percentReduced: w4.costEstimate.savings.tokenPercent,
          moneySavedUsd:  w4.costEstimate.savings.costUsd,
          costAfterUsd:   w4.costEstimate.optimized.costUsd,
          explanation:    optimizationExplanation,
          benchmarks:     w4.benchmarks,
        },
        compiled: {
          systemPrompt:    compiledPromptRaw.systemPrompt,
          userPrompt:      compiledPromptRaw.userPrompt,
          estimatedTokens: estimatedTokens,
          simulation:      w4.tokenSim,
          recommendation:  w4.modelRec,
          confidence:      w4.confidenceScore,
          scorecard:       w4.scorecard,
        },
        trust: {
          securityPassed: w5.securityScan.secure,
          policyPassed:   w5.policyCheck.passed,
          securityScan:   w5.securityScan,
          policyCheck:    w5.policyCheck,
          alerts,
        },
      },
      _internal: {
        intent,
        contextPlan:       contextPlan!,
        compiledPrompt:    compiledPromptRaw,
        costEstimate:      w4.costEstimate,
        totalLatencyMs,
        workspaceLayers:   w1.topology.layers,
        architectureStyle: w1.archProfile.style,
        dependencyRipple:  w2.depSnap?.dependents?.map((d: { path: string }) => d.path) ?? [],
        repoMemoryBlock,
        profile,
        optimizationDiff: { beforeFilesCount, includedCount, compressedCount, referencedCount },
      },
    };

    const result = { ...finalResult, efficiencyScore };

    // Phase 3: push live data to the webview panels (fire-and-forget)
    void panelDataBridge.push(result);

    return result;
  }   // end run()
}     // end PipelineOrchestrator

// ─────────────────────────────────────────────────────────────────────────────
//  Helpers
// ─────────────────────────────────────────────────────────────────────────────

function _emptyDeveloperResult(): DeveloperResult {
  const emptyExplanation: ExplainedOptimization = { decisions: [], savingsPercent: 0, savedTokens: 0, savedUsd: 0, humanSummary: '' };
  const emptySim: TokenSimulationResult = { originalTokens: 0, compressedTokens: 0, predictedInputTokens: 0, predictedOutputTokens: 0, predictedLatencySeconds: 0, predictedCostUsd: 0, confidencePercent: 0 };
  const emptyConf: ConfidenceScore = { confidencePercent: 0, coverageDetails: [] };
  const emptyScore: Scorecard = { scorePercent: 0, issues: [], optimizationNotes: [] };
  const emptySec: SecurityScannerResult = { secure: true, blockedCount: 0, warnings: [] };
  const emptyPolicy: PolicyCheckResult = { passed: true, violations: [] };
  return {
    savings:  { tokensBefore: 0, tokensAfter: 0, percentReduced: 0, moneySavedUsd: 0, costAfterUsd: 0, explanation: emptyExplanation, benchmarks: [] },
    compiled: { systemPrompt: '', userPrompt: '', estimatedTokens: 0, simulation: emptySim, recommendation: { recommended: 'claude-sonnet' as PricingModelKey, displayName: '', complexityScore: 0, reasoning: '', alternatives: [], estimatedQuality: 0 }, confidence: emptyConf, scorecard: emptyScore },
    trust:    { securityPassed: true, policyPassed: true, securityScan: emptySec, policyCheck: emptyPolicy, alerts: [] },
  };
}

function _zeroCost(): CostIntelligenceResult {
  return {
    original:  { costUsd: 0, tokens: 0 },
    optimized: { costUsd: 0, tokens: 0 },
    savings:   { costUsd: 0, costPercent: 0, tokensAbsolute: 0, tokenPercent: 0 },
    grade:     'C',
    qualityConfidence: 0,
  } as unknown as CostIntelligenceResult;
}

export const pipelineOrchestrator = new PipelineOrchestrator();

// ─────────────────────────────────────────────────────────────────────────────
//  Predictive prefetch — call from extension after ~500ms debounce
// ─────────────────────────────────────────────────────────────────────────────

export async function prefetchPipeline(activeFile?: string): Promise<void> {
  await pipelineScheduler.prefetchWave1(
    {
      workspace:    'workspace',
      architecture: 'arch',
      git:          'git',
      knowledge:    `know:${activeFile ?? ''}`,
    },
    {
      workspaceIntelligence,
      architectureIntelligence,
      gitIntelligence,
      knowledgeEngine,
    }
  );
}
