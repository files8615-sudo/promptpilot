/**
 * pipeline/SuccessPredictionEngine.ts
 * ─────────────────────────────────────
 * Initiative 4 — AI Success Prediction
 *
 * Converts the opaque `confidencePercent: 38%` into a structured
 * checklist of named signals that developers can act on.
 *
 * Before:  "Confidence: 38%"
 * After:
 *   Success Probability: 96%
 *   ✓ Relevant files found (auth.ts, JwtService.ts)
 *   ✓ Failing test identified (test_jwt_auth_refresh)
 *   ✓ API contracts detected (FastAPI router)
 *   ✗ Missing: JwtConfig.py — add to workspace for better results
 *
 * Pure function — consumes Wave 1+2 outputs. Zero latency.
 * Output is attached to PipelineResult and rendered in AnalysisPanel.
 */
import type { IntentManifest }    from './IntentEngine';
import type { ContextPlan }       from './ContextEngine';
import type { ConfidenceScore }   from './ConfidenceEngine';
import type { WorkspaceLayer }    from './WorkspaceIntelligence';

// ── Signal types ──────────────────────────────────────────────────────────────

export type SignalStatus = 'pass' | 'fail' | 'warn' | 'info';

export interface PredictionSignal {
  status:      SignalStatus;
  label:       string;         // e.g. "Relevant files found"
  detail:      string;         // e.g. "auth.ts, JwtService.ts"
  actionHint?: string;         // e.g. "Add JwtConfig.py to workspace"
  weight:      number;         // contribution to success% (0–1)
}

export interface SuccessPrediction {
  successPct:  number;               // 0–100 weighted
  signals:     PredictionSignal[];
  summary:     string;               // one-line human-readable
  topHint:     string;               // most impactful improvement tip
}

// ── Weights — must sum to 1 ───────────────────────────────────────────────────
const W_FILES     = 0.30;   // relevant files found in context
const W_TESTS     = 0.25;   // failing test identified (shows clear goal)
const W_ERRORS    = 0.20;   // compiler errors present (gives AI a target)
const W_INTENT    = 0.15;   // intent is specific + actionable
const W_ARCH      = 0.10;   // architecture matched (reduces hallucination)

// ── Engine ────────────────────────────────────────────────────────────────────

export interface PredictionInput {
  intent:          IntentManifest;
  contextPlan:     ContextPlan;
  confidence:      ConfidenceScore;
  workspaceLayers: WorkspaceLayer[];
  diagnosticCount: number;     // from DiagnosticsEngine
  testFailures:    string[];   // from TerminalIntelligence
  archStyle:       string;     // from ArchitectureIntelligence
}

export function computeSuccessPrediction(input: PredictionInput): SuccessPrediction {
  const {
    intent, contextPlan, diagnosticCount, testFailures, archStyle,
  } = input;

  const signals: PredictionSignal[] = [];
  let weightedScore = 0;

  // ── Signal 1: Relevant files ─────────────────────────────────────────────
  const fullFiles = contextPlan.files.filter((f) => f.status === 'FULL');
  if (fullFiles.length > 0) {
    const names = fullFiles.slice(0, 3).map((f) => f.node.path.split('/').pop() ?? f.node.path).join(', ');
    const extra = fullFiles.length > 3 ? ` +${fullFiles.length - 3} more` : '';
    signals.push({
      status:  'pass',
      label:   'Relevant files found',
      detail:  `${names}${extra}`,
      weight:  W_FILES,
    });
    weightedScore += W_FILES * 100;
  } else {
    signals.push({
      status:     'fail',
      label:      'No relevant files found',
      detail:     'Open the files related to this task',
      actionHint: 'Open relevant files in VS Code before optimizing',
      weight:     W_FILES,
    });
    // 0 score for this signal
  }

  // ── Signal 2: Failing test identified ────────────────────────────────────
  if (testFailures.length > 0) {
    const testName = testFailures[0].length > 40
      ? testFailures[0].substring(0, 40) + '…'
      : testFailures[0];
    signals.push({
      status:  'pass',
      label:   'Failing test identified',
      detail:  testName,
      weight:  W_TESTS,
    });
    weightedScore += W_TESTS * 100;
  } else {
    signals.push({
      status:     'info',
      label:      'No failing tests detected',
      detail:     'Tests give AI a clear success criterion',
      actionHint: 'Write or run tests to give AI a clear target',
      weight:     W_TESTS,
    });
    // Partial credit — not a blocker
    weightedScore += W_TESTS * 50;
  }

  // ── Signal 3: Active compiler errors (AI has a specific target) ───────────
  if (diagnosticCount > 0) {
    signals.push({
      status:  'pass',
      label:   'Active errors detected',
      detail:  `${diagnosticCount} compiler error${diagnosticCount > 1 ? 's' : ''} — AI has a clear fix target`,
      weight:  W_ERRORS,
    });
    weightedScore += W_ERRORS * 100;
  } else {
    signals.push({
      status:  'info',
      label:   'No active errors',
      detail:  'Clean codebase — AI will work from intent alone',
      weight:  W_ERRORS,
    });
    // No errors is not bad — just less signal
    weightedScore += W_ERRORS * 70;
  }

  // ── Signal 4: Intent clarity ──────────────────────────────────────────────
  const intentScore = _scoreIntent(intent);
  if (intentScore >= 70) {
    signals.push({
      status:  'pass',
      label:   'Intent is clear and actionable',
      detail:  `${intent.type} · ${intent.domain ?? 'General'} — specific enough for accurate AI response`,
      weight:  W_INTENT,
    });
    weightedScore += W_INTENT * intentScore;
  } else {
    signals.push({
      status:     'warn',
      label:      'Intent is vague',
      detail:     `Type: ${intent.type} — add more context to improve accuracy`,
      actionHint: 'Add specific error messages, function names, or file paths to your prompt',
      weight:     W_INTENT,
    });
    weightedScore += W_INTENT * intentScore;
  }

  // ── Signal 5: Architecture matched ────────────────────────────────────────
  if (archStyle && archStyle !== 'UNKNOWN') {
    signals.push({
      status:  'pass',
      label:   'Architecture detected',
      detail:  `${archStyle} — AI will use framework-appropriate patterns`,
      weight:  W_ARCH,
    });
    weightedScore += W_ARCH * 100;
  } else {
    signals.push({
      status:     'warn',
      label:      'Architecture not detected',
      detail:     'Add framework config files to workspace root',
      actionHint: 'Open package.json, requirements.txt, or Cargo.toml',
      weight:     W_ARCH,
    });
    weightedScore += W_ARCH * 40;
  }

  const successPct = Math.min(100, Math.round(weightedScore));

  // ── Summary line ──────────────────────────────────────────────────────────
  const summary = successPct >= 90
    ? `Strong signals — ${successPct}% success probability`
    : successPct >= 70
    ? `Good signals — ${successPct}% success probability`
    : successPct >= 50
    ? `Moderate signals — ${successPct}% success probability`
    : `Weak signals — ${successPct}% success probability`;

  // ── Top hint = first fail/warn signal's actionHint ────────────────────────
  const topHint =
    signals.find((s) => s.status === 'fail')?.actionHint ??
    signals.find((s) => s.status === 'warn')?.actionHint ??
    'Great — all signals are strong';

  return { successPct, signals, summary, topHint };
}

// ── Helpers ───────────────────────────────────────────────────────────────────

function _scoreIntent(intent: IntentManifest): number {
  // BUG_FIX/REFACTOR/TESTING/SECURITY intents are the most actionable (specific target)
  const specificTypes: IntentManifest['type'][] = ['BUG_FIX', 'REFACTOR', 'TESTING', 'SECURITY'];
  if (specificTypes.includes(intent.type)) { return 90; }

  // DOCUMENTATION/ARCHITECTURE are moderate
  if (intent.type === 'DOCUMENTATION' || intent.type === 'ARCHITECTURE') { return 70; }

  // FEATURE is vague without domain context
  if (intent.domain) { return 65; }

  // UNKNOWN or no domain
  return 35;
}
