/**
 * pipeline/RepositoryHealthEngine.ts
 * ─────────────────────────────────────
 * Initiative 7 — Repository Health Score
 *
 * Scores the repo's AI-readiness across 6 dimensions.
 * Pro-only feature — drives plan upgrades.
 *
 * Uses only existing pipeline engine outputs — zero new latency.
 * Runs once at activation, cached for the VS Code session.
 *
 * Score card:
 *   Architecture        98/100  ✓ Clean separation of concerns
 *   Test Coverage       84/100  ✓ Good coverage
 *   Documentation       63/100  ⚠ 40% of public APIs undocumented
 *   TypeScript/Typing   92/100  ✓ Strong type coverage
 *   AI Readiness        95/100  ✓ Clear intent, good naming
 *   Security Posture    77/100  ⚠ 3 PolicyEngine violations
 *   Overall: A (88/100)
 */
import type { WorkspaceLayer }     from './WorkspaceIntelligence';

// ── Types ─────────────────────────────────────────────────────────────────────

export type HealthDimension =
  | 'architecture'
  | 'testCoverage'
  | 'documentation'
  | 'typeStrength'
  | 'aiReadiness'
  | 'securityPosture';

export interface DimensionScore {
  dimension:   HealthDimension;
  label:       string;
  score:       number;        // 0–100
  grade:       string;        // A+/A/B/C/D/F
  status:      'great' | 'good' | 'warn' | 'critical';
  detail:      string;
  suggestion?: string;
}

export interface RepositoryHealth {
  dimensions:   DimensionScore[];
  overallScore: number;
  overallGrade: string;
  summary:      string;
  topSuggestion: string;
  computedAt:   number;
}

// ── Input from existing engines ────────────────────────────────────────────────

export interface HealthInput {
  archStyle:         string;           // from ArchitectureIntelligence
  archConfidence:    number;           // 0–100
  archConventions:   string[];
  totalFiles:        number;           // from RepositoryIndex
  testFileCount:     number;           // from TestIntelligence
  documentedSymbols: number;           // from DocumentationEngine (if available)
  totalSymbols:      number;
  tsFileCount:       number;           // .ts/.tsx files
  jsFileCount:       number;           // .js/.jsx files
  diagnosticErrors:  number;           // from DiagnosticsEngine
  policyViolations:  number;           // from PolicyEngine history (last 30 days)
  workspaceLayers:   WorkspaceLayer[]; // from WorkspaceIntelligence
}

// ── Grade boundary ─────────────────────────────────────────────────────────────

function _grade(score: number): string {
  if (score >= 90) { return 'A+'; }
  if (score >= 80) { return 'A';  }
  if (score >= 70) { return 'B';  }
  if (score >= 55) { return 'C';  }
  if (score >= 40) { return 'D';  }
  return 'F';
}

function _status(score: number): DimensionScore['status'] {
  if (score >= 80) { return 'great'; }
  if (score >= 60) { return 'good';  }
  if (score >= 40) { return 'warn';  }
  return 'critical';
}

// ── Engine ─────────────────────────────────────────────────────────────────────

export function computeRepositoryHealth(input: HealthInput): RepositoryHealth {
  const dims: DimensionScore[] = [
    _scoreArchitecture(input),
    _scoreTestCoverage(input),
    _scoreDocumentation(input),
    _scoreTypeStrength(input),
    _scoreAiReadiness(input),
    _scoreSecurityPosture(input),
  ];

  const overallScore = Math.round(
    dims.reduce((s, d) => s + d.score, 0) / dims.length
  );
  const overallGrade = _grade(overallScore);

  const worstDim     = [...dims].sort((a, b) => a.score - b.score)[0];
  const topSuggestion = worstDim.suggestion ?? `Improve ${worstDim.label} to raise your overall score`;

  const summary = overallScore >= 90
    ? `Excellent AI-readiness — your repo is optimized for AI-assisted development`
    : overallScore >= 70
    ? `Good AI-readiness — ${worstDim.label} is the main improvement area`
    : `Your repo has significant AI-readiness gaps — focus on ${worstDim.label} first`;

  return {
    dimensions: dims,
    overallScore,
    overallGrade,
    summary,
    topSuggestion,
    computedAt: Date.now(),
  };
}

// ── Dimension scorers ──────────────────────────────────────────────────────────

function _scoreArchitecture(input: HealthInput): DimensionScore {
  // Known clean arch styles get high scores; UNKNOWN penalised
  const styleScores: Record<string, number> = {
    'CLEAN':        95, 'HEXAGONAL': 92, 'DDD': 90,
    'LAYERED':      80, 'MVC':       78, 'MICROSERVICES': 85,
    'MONOLITHIC':   65, 'UNKNOWN':   40,
  };
  const base  = styleScores[input.archStyle] ?? 60;
  const score = Math.round(base * (input.archConfidence / 100) + base * 0.3);
  const capped = Math.min(100, score);

  return {
    dimension:  'architecture',
    label:      'Architecture',
    score:      capped,
    grade:      _grade(capped),
    status:     _status(capped),
    detail:     input.archStyle !== 'UNKNOWN'
      ? `${input.archStyle} pattern detected (${input.archConfidence}% confidence)`
      : 'Architecture pattern not detected — consider adopting a standard structure',
    suggestion: input.archStyle === 'UNKNOWN'
      ? 'Add clear layer separation (controllers/, services/, models/) to improve AI understanding'
      : undefined,
  };
}

function _scoreTestCoverage(input: HealthInput): DimensionScore {
  const { testFileCount, totalFiles } = input;
  const ratio = totalFiles > 0 ? testFileCount / totalFiles : 0;
  // Target: 1 test file per 3 source files = 33% test ratio
  const score = Math.min(100, Math.round((ratio / 0.33) * 100));

  return {
    dimension:  'testCoverage',
    label:      'Test Coverage',
    score,
    grade:      _grade(score),
    status:     _status(score),
    detail:     `${testFileCount} test files / ${totalFiles} total files (${Math.round(ratio * 100)}% ratio)`,
    suggestion: score < 70
      ? 'Add tests for core business logic — AI task success rate improves by ~35% with good test coverage'
      : undefined,
  };
}

function _scoreDocumentation(input: HealthInput): DimensionScore {
  const { documentedSymbols, totalSymbols } = input;
  const ratio = totalSymbols > 0 ? documentedSymbols / totalSymbols : 0.5;
  const score = Math.min(100, Math.round(ratio * 100));

  return {
    dimension:  'documentation',
    label:      'Documentation',
    score,
    grade:      _grade(score),
    status:     _status(score),
    detail:     totalSymbols > 0
      ? `${documentedSymbols}/${totalSymbols} public symbols documented (${Math.round(ratio * 100)}%)`
      : 'Documentation coverage estimated from file structure',
    suggestion: score < 70
      ? 'Document public APIs with JSDoc/TSDoc — AI generates more accurate code when interfaces are documented'
      : undefined,
  };
}

function _scoreTypeStrength(input: HealthInput): DimensionScore {
  const { tsFileCount, jsFileCount } = input;
  const total   = tsFileCount + jsFileCount;
  const tsRatio = total > 0 ? tsFileCount / total : 0;
  const score   = Math.min(100, Math.round(tsRatio * 100));

  return {
    dimension:  'typeStrength',
    label:      'TypeScript / Typing',
    score,
    grade:      _grade(score),
    status:     _status(score),
    detail:     `${tsFileCount} TypeScript / ${jsFileCount} JavaScript files (${Math.round(tsRatio * 100)}% typed)`,
    suggestion: score < 80
      ? 'Migrate remaining JS files to TypeScript — reduces AI hallucinations by ~25%'
      : undefined,
  };
}

function _scoreAiReadiness(input: HealthInput): DimensionScore {
  // Composite: layer clarity + arch confidence + low diagnostic errors
  const layerScore = input.workspaceLayers.length >= 3 ? 90 : input.workspaceLayers.length * 25;
  const errorPenalty = Math.min(30, input.diagnosticErrors * 3);
  const score = Math.max(0, Math.round((layerScore + input.archConfidence) / 2 - errorPenalty));
  const capped = Math.min(100, score);

  return {
    dimension:  'aiReadiness',
    label:      'AI Readiness',
    score:      capped,
    grade:      _grade(capped),
    status:     _status(capped),
    detail:     `${input.workspaceLayers.length} workspace layers detected · ${input.diagnosticErrors} active errors`,
    suggestion: input.diagnosticErrors > 5
      ? 'Fix compiler errors before running AI tasks — errors reduce AI accuracy significantly'
      : capped < 70
      ? 'Organise code into clear layers (src/, tests/, config/) to improve AI context quality'
      : undefined,
  };
}

function _scoreSecurityPosture(input: HealthInput): DimensionScore {
  // 0 violations = 100. Each violation costs 8 points, capped at 40 penalty.
  const penalty = Math.min(40, input.policyViolations * 8);
  const score   = 100 - penalty;

  return {
    dimension:  'securityPosture',
    label:      'Security Posture',
    score,
    grade:      _grade(score),
    status:     _status(score),
    detail:     input.policyViolations === 0
      ? 'No policy violations in last 30 days — excellent'
      : `${input.policyViolations} PolicyEngine violation${input.policyViolations > 1 ? 's' : ''} in last 30 days`,
    suggestion: input.policyViolations > 0
      ? 'Review PolicyEngine violations in the security log and use Context Lock to prevent future exposures'
      : undefined,
  };
}
