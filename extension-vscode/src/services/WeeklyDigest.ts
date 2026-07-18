/**
 * services/WeeklyDigest.ts
 * ──────────────────────────
 * Monday morning AI Efficiency digest notification.
 *
 * Fires once per week (Monday ~9am local time) if the developer
 * ran ≥ 3 optimizations that week. Never fires if less usage —
 * avoids annoying inactive users.
 *
 * Content:
 *   "This week: A grade average. Saved $12.40.
 *    Your best prompt saved 71% on tokens."
 *
 * Developer can dismiss permanently via "Don't show again".
 * Stored in VS Code globalState so it persists across restarts.
 */
import * as vscode from 'vscode';
import { useStore } from '../store';
import { logStructured } from '../utils/logger';

const DIGEST_KEY          = 'promptpilot.weeklyDigest.lastShown';
const DIGEST_SUPPRESSED   = 'promptpilot.weeklyDigest.suppressed';
const MIN_OPTIMIZATIONS   = 3;      // minimum runs in last 7 days to show
const ONE_WEEK_MS         = 7 * 24 * 60 * 60 * 1000;

export class WeeklyDigest implements vscode.Disposable {
  private _timer: ReturnType<typeof setInterval> | null = null;

  constructor(private readonly _ctx: vscode.ExtensionContext) {}

  /** Start the Monday check. Fires every hour — lightweight check. */
  start(): void {
    // Check immediately on start (catches missed digests)
    this._check();
    // Then check every hour
    this._timer = setInterval(() => this._check(), 60 * 60 * 1000);
  }

  private _check(): void {
    try {
      const suppressed = this._ctx.globalState.get<boolean>(DIGEST_SUPPRESSED, false);
      if (suppressed) { return; }

      const now       = new Date();
      const dayOfWeek = now.getDay();   // 0=Sun, 1=Mon
      const hour      = now.getHours();

      // Only fire on Monday between 8am and 11am
      if (dayOfWeek !== 1 || hour < 8 || hour > 11) { return; }

      const lastShown = this._ctx.globalState.get<number>(DIGEST_KEY, 0);
      if (Date.now() - lastShown < ONE_WEEK_MS) { return; }

      // Count optimizations in last 7 days
      const history = useStore.getState().efficiencyHistory;
      const cutoff  = Date.now() - ONE_WEEK_MS;
      const recent  = history.filter((e) => e.ts >= cutoff);

      if (recent.length < MIN_OPTIMIZATIONS) {
        logStructured('info', 'weekly-digest', 'skipped — not enough activity', { count: recent.length });
        return;
      }

      // Compute week stats
      const avgScore   = Math.round(recent.reduce((s, e) => s + e.score, 0) / recent.length);
      const avgGrade   = this._scoreToGrade(avgScore);

      const { sessionStats, recentResults } = useStore.getState();
      const monthlySaved = sessionStats.totalCostSaved.toFixed(2);

      const recentROI  = recentResults.filter((r) => r.ts >= cutoff);
      const bestToken  = recentROI.length > 0
        ? Math.max(...recentROI.map((r) => r.tokenReductionPct))
        : 0;

      const msg = [
        `PromptPilot Weekly Digest`,
        `Grade: ${avgGrade} average (${avgScore}/100) · ${recent.length} optimizations`,
        `Saved $${monthlySaved} this month · Best: ${bestToken}% token reduction`,
      ].join('\n');

      logStructured('info', 'weekly-digest', 'showing digest', { avgGrade, optimizations: recent.length });

      void vscode.window.showInformationMessage(
        msg,
        'View Dashboard',
        "Don't show again",
      ).then((choice) => {
        if (choice === 'View Dashboard') {
          void vscode.commands.executeCommand('universal-ai.openPanel');
        }
        if (choice === "Don't show again") {
          void this._ctx.globalState.update(DIGEST_SUPPRESSED, true);
        }
      });

      void this._ctx.globalState.update(DIGEST_KEY, Date.now());
    } catch (err) {
      logStructured('warn', 'weekly-digest', 'check failed', { err: String(err) });
    }
  }

  private _scoreToGrade(score: number): string {
    if (score >= 90) { return 'A+'; }
    if (score >= 80) { return 'A'; }
    if (score >= 70) { return 'B'; }
    if (score >= 55) { return 'C'; }
    if (score >= 40) { return 'D'; }
    return 'F';
  }

  dispose(): void {
    if (this._timer) { clearInterval(this._timer); this._timer = null; }
  }
}
