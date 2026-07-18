/**
 * pipeline/SpendTracker.ts
 * ─────────────────────────
 * Corporate Spend Tracker & Budget Enforcer
 *
 * Keeps track of cumulative spending across sessions and checks thresholds
 * to warn developers or block queries when exceeding organizational spend limits.
 */
import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { logStructured } from '../utils/logger';

export interface SpendLimits {
  dailyLimitUsd: number;
  monthlyLimitUsd: number;
}

export interface SpendState {
  dailyTotal: number;
  monthlyTotal: number;
  lastResetDay: string;  // YYYY-MM-DD
  lastResetMonth: string; // YYYY-MM
}

export class SpendTracker {
  private _spendPath: string | null = null;
  private _limits: SpendLimits = { dailyLimitUsd: 5.0, monthlyLimitUsd: 50.0 };
  private _state: SpendState = { dailyTotal: 0, monthlyTotal: 0, lastResetDay: '', lastResetMonth: '' };

  constructor(context?: vscode.ExtensionContext) {
    if (context) {
      const dir = context.storageUri?.fsPath || context.globalStorageUri.fsPath;
      if (!fs.existsSync(dir)) {
        try {
          fs.mkdirSync(dir, { recursive: true });
        } catch { /* ignore */ }
      }
      this._spendPath = path.join(dir, 'promptpilot_spend.json');
      this._loadLimits();
      void this._loadState();
    }
  }

  /** Record completed query cost */
  async recordSpend(costUsd: number): Promise<void> {
    this._checkReset();
    this._state.dailyTotal += costUsd;
    this._state.monthlyTotal += costUsd;
    await this._saveState();

    logStructured('info', 'spend', `recorded spend of $${costUsd.toFixed(4)}. Daily total: $${this._state.dailyTotal.toFixed(4)}`);
  }

  /** Returns true if user has exceeded limits */
  isOverLimit(): { daily: boolean; monthly: boolean } {
    this._checkReset();
    return {
      daily: this._state.dailyTotal >= this._limits.dailyLimitUsd,
      monthly: this._state.monthlyTotal >= this._limits.monthlyLimitUsd,
    };
  }

  getSpendState(): SpendState {
    this._checkReset();
    return { ...this._state };
  }

  getLimits(): SpendLimits {
    return { ...this._limits };
  }

  private _checkReset(): void {
    const now = new Date();
    const currentDay = now.toISOString().split('T')[0];
    const currentMonth = currentDay.substring(0, 7);

    if (this._state.lastResetDay !== currentDay) {
      this._state.dailyTotal = 0;
      this._state.lastResetDay = currentDay;
    }
    if (this._state.lastResetMonth !== currentMonth) {
      this._state.monthlyTotal = 0;
      this._state.lastResetMonth = currentMonth;
    }
  }

  private _loadLimits(): void {
    const config = vscode.workspace.getConfiguration('universal-ai');
    this._limits.dailyLimitUsd = config.get<number>('dailySpendLimit') ?? 5.0;
    this._limits.monthlyLimitUsd = config.get<number>('monthlySpendLimit') ?? 50.0;
  }

  private async _loadState(): Promise<void> {
    if (!this._spendPath || !fs.existsSync(this._spendPath)) {
      this._checkReset();
      return;
    }
    try {
      const raw = await fs.promises.readFile(this._spendPath, 'utf8');
      this._state = JSON.parse(raw) as SpendState;
      this._checkReset();
    } catch {
      this._checkReset();
    }
  }

  private async _saveState(): Promise<void> {
    if (!this._spendPath) { return; }
    try {
      await fs.promises.writeFile(this._spendPath, JSON.stringify(this._state, null, 2), 'utf8');
    } catch (err) {
      logStructured('error', 'spend', 'failed to save spend state', { err: String(err) });
    }
  }
}

/** Singleton */
export const spendTracker = new SpendTracker();
