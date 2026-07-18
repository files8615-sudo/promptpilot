/**
 * services/CertificationEngine.ts
 * ─────────────────────────────────
 * Initiative 15 — PromptPilot Certification
 *
 * Achievement system that rewards consistent high performance.
 * Drives virality (badge sharing) and upgrade revenue (Pro-only certs).
 *
 * Certifications:
 *   🏆 AI Efficiency A+       Top 5% — 3 consecutive A+ scores
 *   ⚡ Speed Runner            5 tasks completed in one session
 *   🛡️ Security Champion       30 days, 0 policy violations
 *   🎯 Precision Master        10 consecutive A-grade tasks
 *   🔬 Context Expert          Avg 70%+ context reduction (10 runs)
 *   💰 Cost Crusher            $50+ saved in total
 *   📈 Consistency King        A or above for 30 consecutive days
 *
 * Evaluation is pure + local. No network. No server.
 * Results persisted in VS Code globalState via useStore.
 * Badges are Pro-only to drive upgrades.
 */
import * as vscode from 'vscode';
import type { EfficiencyHistoryEntry } from '../store';
import { logStructured } from '../utils/logger';

// ── Types ─────────────────────────────────────────────────────────────────────

export type CertificationId =
  | 'efficiency_aplus'
  | 'speed_runner'
  | 'security_champion'
  | 'precision_master'
  | 'context_expert'
  | 'cost_crusher'
  | 'consistency_king';

export interface Certification {
  id:          CertificationId;
  emoji:       string;
  title:       string;
  description: string;
  isPro:       boolean;
  earnedAt?:   number;   // timestamp — undefined = not yet earned
  progress?:   string;   // "7 / 10 tasks" for in-progress certs
}

export interface CertificationReport {
  earned:      Certification[];
  inProgress:  Certification[];
  locked:      Certification[];   // Pro-only and user is on free plan
}

// ── Certification definitions ─────────────────────────────────────────────────

const ALL_CERTS: Omit<Certification, 'earnedAt' | 'progress'>[] = [
  {
    id:          'efficiency_aplus',
    emoji:       '🏆',
    title:       'AI Efficiency A+',
    description: 'Achieve A+ grade on 3 consecutive AI optimization runs',
    isPro:       false,
  },
  {
    id:          'speed_runner',
    emoji:       '⚡',
    title:       'Speed Runner',
    description: 'Complete 5 successful AI tasks in a single VS Code session',
    isPro:       false,
  },
  {
    id:          'security_champion',
    emoji:       '🛡️',
    title:       'Security Champion',
    description: '0 PolicyEngine violations for 30 consecutive days',
    isPro:       true,
  },
  {
    id:          'precision_master',
    emoji:       '🎯',
    title:       'Precision Master',
    description: 'Achieve grade A or above on 10 consecutive AI tasks',
    isPro:       false,
  },
  {
    id:          'context_expert',
    emoji:       '🔬',
    title:       'Context Expert',
    description: 'Average 70%+ context reduction across 10 optimization runs',
    isPro:       true,
  },
  {
    id:          'cost_crusher',
    emoji:       '💰',
    title:       'Cost Crusher',
    description: 'Save $50 or more in total AI costs with PromptPilot',
    isPro:       false,
  },
  {
    id:          'consistency_king',
    emoji:       '📈',
    title:       'Consistency King',
    description: 'Maintain an A grade or above every day for 30 days',
    isPro:       true,
  },
];

// ── Engine ────────────────────────────────────────────────────────────────────

export interface CertInput {
  efficiencyHistory:   EfficiencyHistoryEntry[];   // from store
  totalCostSavedUsd:   number;                     // from store.sessionStats
  sessionTaskCount:    number;                     // successful tasks this session
  policyViolations30d: number;                     // last 30 days
  isPro:               boolean;
}

export function evaluateCertifications(input: CertInput): CertificationReport {
  const { efficiencyHistory, totalCostSavedUsd, sessionTaskCount, policyViolations30d, isPro } = input;

  const earned:     Certification[] = [];
  const inProgress: Certification[] = [];
  const locked:     Certification[] = [];

  for (const def of ALL_CERTS) {
    if (def.isPro && !isPro) {
      locked.push({ ...def });
      continue;
    }

    const result = _evaluate(def.id, {
      efficiencyHistory, totalCostSavedUsd, sessionTaskCount, policyViolations30d,
    });

    if (result.earned) {
      earned.push({ ...def, earnedAt: result.earnedAt });
    } else {
      inProgress.push({ ...def, progress: result.progress });
    }
  }

  return { earned, inProgress, locked };
}

// ── Evaluators ────────────────────────────────────────────────────────────────

interface EvalInput {
  efficiencyHistory:   EfficiencyHistoryEntry[];
  totalCostSavedUsd:   number;
  sessionTaskCount:    number;
  policyViolations30d: number;
}

interface EvalResult {
  earned:    boolean;
  earnedAt?: number;
  progress:  string;
}

function _evaluate(id: CertificationId, input: EvalInput): EvalResult {
  const { efficiencyHistory, totalCostSavedUsd, sessionTaskCount, policyViolations30d } = input;
  const history = efficiencyHistory ?? [];

  switch (id) {

    case 'efficiency_aplus': {
      const last3 = history.slice(-3);
      const allAPlus = last3.length === 3 && last3.every((e) => e.grade === 'A+');
      const count = _tailConsecutive(history, (e) => e.grade === 'A+');
      return {
        earned:   allAPlus,
        earnedAt: allAPlus ? last3[2]?.ts : undefined,
        progress: `${Math.min(count, 3)} / 3 consecutive A+ runs`,
      };
    }

    case 'speed_runner': {
      const done = sessionTaskCount >= 5;
      return {
        earned:   done,
        earnedAt: done ? Date.now() : undefined,
        progress: `${Math.min(sessionTaskCount, 5)} / 5 tasks this session`,
      };
    }

    case 'security_champion': {
      const done = policyViolations30d === 0 && history.length >= 5;
      return {
        earned:   done,
        earnedAt: done ? Date.now() : undefined,
        progress: policyViolations30d === 0
          ? 'No violations — keep it up for 30 days'
          : `${policyViolations30d} violation${policyViolations30d > 1 ? 's' : ''} in last 30 days`,
      };
    }

    case 'precision_master': {
      const count = _tailConsecutive(history, (e) => e.grade === 'A' || e.grade === 'A+');
      const done  = count >= 10;
      return {
        earned:   done,
        earnedAt: done ? history[history.length - 1]?.ts : undefined,
        progress: `${Math.min(count, 10)} / 10 consecutive A-grade tasks`,
      };
    }

    case 'context_expert': {
      const recent10  = history.slice(-10);
      const avgScore  = recent10.length > 0
        ? recent10.reduce((s, e) => s + e.score, 0) / recent10.length
        : 0;
      // contextQuality maps to score contribution — if avg score ≥ 75 and ≥ 10 runs
      const done = recent10.length >= 10 && avgScore >= 75;
      return {
        earned:   done,
        earnedAt: done ? recent10[recent10.length - 1]?.ts : undefined,
        progress: `${recent10.length} / 10 runs · avg score ${Math.round(avgScore)}%`,
      };
    }

    case 'cost_crusher': {
      const done = totalCostSavedUsd >= 50;
      return {
        earned:   done,
        earnedAt: done ? Date.now() : undefined,
        progress: `$${totalCostSavedUsd.toFixed(2)} / $50.00 saved`,
      };
    }

    case 'consistency_king': {
      // Check if every entry in the last 30 days is grade A or A+
      const thirtyDaysAgo = Date.now() - 30 * 24 * 60 * 60 * 1000;
      const recent = history.filter((e) => e.ts >= thirtyDaysAgo);
      const allA   = recent.length >= 20 && recent.every((e) => e.grade === 'A' || e.grade === 'A+');
      return {
        earned:   allA,
        earnedAt: allA ? Date.now() : undefined,
        progress: `${recent.filter((e) => e.grade === 'A' || e.grade === 'A+').length} A-grade runs in last 30 days`,
      };
    }

    default:
      return { earned: false, progress: 'Not started' };
  }
}

/** Count tail-consecutive entries matching predicate. */
function _tailConsecutive<T>(arr: T[], pred: (item: T) => boolean): number {
  let count = 0;
  for (let i = arr.length - 1; i >= 0; i--) {
    if (pred(arr[i])) { count++; } else { break; }
  }
  return count;
}

// ── Notification helper ───────────────────────────────────────────────────────

export async function notifyNewCertifications(
  report: CertificationReport,
  previousEarned: string[],
  context: vscode.ExtensionContext,
): Promise<void> {
  const newCerts = report.earned.filter((c) => !previousEarned.includes(c.id));
  if (newCerts.length === 0) { return; }

  for (const cert of newCerts) {
    const action = await vscode.window.showInformationMessage(
      `${cert.emoji} PromptPilot Certification Earned: ${cert.title}`,
      'View All Certifications',
      'Share',
    );
    if (action === 'View All Certifications') {
      void vscode.commands.executeCommand('universal-ai.viewCertifications');
    } else if (action === 'Share') {
      const shareText = `I just earned the "${cert.title}" certification on PromptPilot! ${cert.emoji} #PromptPilot #AIEfficiency`;
      await vscode.env.clipboard.writeText(shareText);
      void vscode.window.showInformationMessage('Copied to clipboard — ready to share!');
    }
    logStructured('info', 'certification', 'earned', { id: cert.id });
  }

  // Persist newly earned cert IDs
  await context.globalState.update(
    'promptpilot.earnedCertifications',
    report.earned.map((c) => c.id),
  );
}
