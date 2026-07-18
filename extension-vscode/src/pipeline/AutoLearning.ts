/**
 * pipeline/AutoLearning.ts
 * ─────────────────────────
 * Personalization & Auto Learning Preferences Engine
 *
 * Captures user rejections, reviews, and edits to learn personal coding style
 * (e.g., favoring minimal unified diffs, full files, or specific comment removals).
 */
import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { logStructured } from '../utils/logger';

export interface UserPreferenceState {
  rejectionCount: Record<string, number>;
  preferredCompressionLevel: number;
  outputFormatPreference?: string;
}

export class AutoLearning {
  private _prefPath: string | null = null;
  private _state: UserPreferenceState = {
    rejectionCount: {},
    preferredCompressionLevel: 1, // Balanced cleans
  };

  constructor(context?: vscode.ExtensionContext) {
    if (context) {
      const dir = context.storageUri?.fsPath || context.globalStorageUri.fsPath;
      if (!fs.existsSync(dir)) {
        try {
          fs.mkdirSync(dir, { recursive: true });
        } catch { /* ignore */ }
      }
      this._prefPath = path.join(dir, 'promptpilot_learning.json');
      void this._load();
    }
  }

  /** Record when a developer rejects an optimization suggestion */
  async learnFromRejection(intentType: string, reason?: string): Promise<void> {
    const key = intentType.toLowerCase();
    this._state.rejectionCount[key] = (this._state.rejectionCount[key] || 0) + 1;

    // If rejections accumulate, degrade compression sensitivity (prefer more details)
    if (this._state.rejectionCount[key] >= 3) {
      this._state.preferredCompressionLevel = 0; // fallback to L0 (Original)
      logStructured('info', 'learning', `auto-learning triggered: fallback to L0 original context for ${intentType}`);
    }

    if (reason && reason.toLowerCase().includes('diff')) {
      this._state.outputFormatPreference = 'UNIFIED_DIFF';
    }

    await this._save();
  }

  getPreferences(): UserPreferenceState {
    return { ...this._state };
  }

  private async _load(): Promise<void> {
    if (!this._prefPath || !fs.existsSync(this._prefPath)) { return; }
    try {
      const raw = await fs.promises.readFile(this._prefPath, 'utf8');
      this._state = JSON.parse(raw) as UserPreferenceState;
    } catch { /* ignore */ }
  }

  private async _save(): Promise<void> {
    if (!this._prefPath) { return; }
    try {
      await fs.promises.writeFile(this._prefPath, JSON.stringify(this._state, null, 2), 'utf8');
    } catch (err) {
      logStructured('error', 'learning', 'failed to save learning state', { err: String(err) });
    }
  }
}

/** Singleton */
export const autoLearning = new AutoLearning();
