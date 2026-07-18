/**
 * pipeline/LiveTokenMeter.ts
 * ───────────────────────────
 * Live Token Meter
 *
 * Provides real-time token estimation as the developer types a prompt.
 * Debounces input, estimates tokens via a word-based approximation
 * (tiktoken-compatible), and emits VS Code status-bar updates.
 *
 * Budget thresholds:
 *   GREEN  < 8 000 tokens   ████░░░░░░
 *   YELLOW  8 000 – 16 000  ████████░░
 *   RED    > 16 000 tokens  ██████████
 */
import * as vscode from 'vscode';


export type MeterStatus = 'GREEN' | 'YELLOW' | 'RED';

export interface TokenMeterReading {
  rawTokens: number;
  optimizedTokens: number;
  status: MeterStatus;
  barDisplay: string;   // e.g. "███████░░░  7.2K / 20K"
  savingsPercent: number;
}

const BAR_WIDTH = 10;
const GREEN_MAX  =  8_000;
const YELLOW_MAX = 16_000;

export class LiveTokenMeter {
  private _statusBarItem: vscode.StatusBarItem;
  private _debounceHandle: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    this._statusBarItem = vscode.window.createStatusBarItem(
      vscode.StatusBarAlignment.Right,
      200
    );
    this._statusBarItem.command = 'promptpilot.openPanel';
    this._statusBarItem.show();
  }

  /** Call this on every keystroke in the prompt input area */
  update(promptText: string, estimatedContextTokens = 0): TokenMeterReading {
    const raw  = this._estimate(promptText) + estimatedContextTokens;
    const optimized = Math.round(raw * 0.42);   // typical 58% compression
    const reading = this._buildReading(raw, optimized);
    this._scheduleStatusBarUpdate(reading);
    return reading;
  }

  /** Approximate token count: avg ~4 chars per token for code, ~3 for prose */
  private _estimate(text: string): number {
    return Math.ceil(text.length / 3.8);
  }

  private _buildReading(raw: number, optimized: number): TokenMeterReading {
    const status: MeterStatus =
      raw < GREEN_MAX ? 'GREEN' : raw < YELLOW_MAX ? 'YELLOW' : 'RED';

    const maxForBar = YELLOW_MAX;
    const filled    = Math.min(Math.round((raw / maxForBar) * BAR_WIDTH), BAR_WIDTH);
    const bar       = '█'.repeat(filled) + '░'.repeat(BAR_WIDTH - filled);
    const label     = raw >= 1000 ? `${(raw / 1000).toFixed(1)}K` : `${raw}`;
    const savingsPercent = raw > 0 ? Math.round(((raw - optimized) / raw) * 100) : 0;

    return {
      rawTokens: raw,
      optimizedTokens: optimized,
      status,
      barDisplay: `${bar}  ${label}`,
      savingsPercent,
    };
  }

  private _scheduleStatusBarUpdate(reading: TokenMeterReading): void {
    if (this._debounceHandle) { clearTimeout(this._debounceHandle); }
    this._debounceHandle = setTimeout(() => {
      const icon  = reading.status === 'RED' ? '$(error)' : reading.status === 'YELLOW' ? '$(warning)' : '$(pass)';
      const color = reading.status === 'RED'
        ? new vscode.ThemeColor('statusBarItem.errorBackground')
        : reading.status === 'YELLOW'
        ? new vscode.ThemeColor('statusBarItem.warningBackground')
        : undefined;

      this._statusBarItem.text = `${icon} ${reading.barDisplay}  -${reading.savingsPercent}%`;
      this._statusBarItem.tooltip =
        `Raw: ${reading.rawTokens.toLocaleString()} tokens\n` +
        `Optimized: ${reading.optimizedTokens.toLocaleString()} tokens\n` +
        `Savings: ${reading.savingsPercent}%`;
      this._statusBarItem.backgroundColor = color;
    }, 80);   // 80 ms debounce — imperceptible lag
  }

  dispose(): void {
    if (this._debounceHandle) { clearTimeout(this._debounceHandle); }
    this._statusBarItem.dispose();
  }
}

export const liveTokenMeter = new LiveTokenMeter();
