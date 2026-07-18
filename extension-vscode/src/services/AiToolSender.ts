/**
 * services/AiToolSender.ts
 * ──────────────────────────
 * One-Click Send — detects installed AI tools and dispatches the
 * optimized prompt to the right destination without manual copy-paste.
 *
 * Detection priority:
 *   1. Claude Code extension  (claude-ai.claude-vscode)
 *   2. Cursor (detected via process env / extension id)
 *   3. GitHub Copilot Chat    (github.copilot-chat)
 *   4. VS Code built-in chat  (workbench.action.chat.open)
 *   5. Clipboard fallback     (always works)
 *
 * Security: only dispatches compiledPrompt.userPrompt — the post-
 * SecurityScanner, post-PolicyEngine sanitized output.
 */
import * as vscode from 'vscode';
import { logStructured } from '../utils/logger';

export type AiToolTarget = 'claude' | 'copilot' | 'vscode-chat' | 'clipboard';

export interface SendResult {
  target:  AiToolTarget;
  success: boolean;
  method:  string;
}

// ── Extension IDs ──────────────────────────────────────────────────────────────
const EXT_CLAUDE   = 'claude-ai.claude-vscode';
const EXT_COPILOT  = 'github.copilot-chat';

class AiToolSender {
  private _detected: AiToolTarget | null = null;

  /** Call once on extension activation to cache the detection result. */
  detect(): AiToolTarget {
    if (this._detected) { return this._detected; }

    if (vscode.extensions.getExtension(EXT_CLAUDE)) {
      this._detected = 'claude';
      logStructured('info', 'ai-tool-sender', 'detected Claude Code');
      return 'claude';
    }

    if (vscode.extensions.getExtension(EXT_COPILOT)) {
      this._detected = 'copilot';
      logStructured('info', 'ai-tool-sender', 'detected GitHub Copilot Chat');
      return 'copilot';
    }

    // VS Code 1.90+ ships built-in chat
    const builtinChat = vscode.commands.getCommands(true);
    void builtinChat.then((cmds) => {
      if (cmds.includes('workbench.action.chat.open')) {
        this._detected = 'vscode-chat';
        logStructured('info', 'ai-tool-sender', 'detected VS Code built-in chat');
      } else {
        this._detected = 'clipboard';
        logStructured('info', 'ai-tool-sender', 'no AI tool detected — using clipboard');
      }
    });

    return this._detected ?? 'clipboard';
  }

  /** Force re-detection (e.g. user installs Claude while VS Code is open). */
  invalidate(): void { this._detected = null; }

  /**
   * Send the sanitized optimized prompt to the best available AI tool.
   * Always succeeds — falls back to clipboard if the primary target fails.
   */
  async send(optimizedPrompt: string, preferredTarget?: AiToolTarget): Promise<SendResult> {
    const target = preferredTarget ?? this.detect();
    logStructured('info', 'ai-tool-sender', `sending to ${target}`, { chars: optimizedPrompt.length });

    try {
      switch (target) {
        case 'claude':
          return await this._sendToClaude(optimizedPrompt);

        case 'copilot':
          return await this._sendToCopilot(optimizedPrompt);

        case 'vscode-chat':
          return await this._sendToVscodeChat(optimizedPrompt);

        default:
          return await this._copyToClipboard(optimizedPrompt);
      }
    } catch (err) {
      logStructured('warn', 'ai-tool-sender', `${target} dispatch failed, falling back to clipboard`, { err });
      return this._copyToClipboard(optimizedPrompt);
    }
  }

  // ── Private dispatch methods ─────────────────────────────────────────────────

  private async _sendToClaude(prompt: string): Promise<SendResult> {
    // Claude Code exposes `claude.sendToChat` — passes the prompt directly into chat
    await vscode.commands.executeCommand('claude.sendToChat', prompt);
    return { target: 'claude', success: true, method: 'claude.sendToChat' };
  }

  private async _sendToCopilot(prompt: string): Promise<SendResult> {
    // GitHub Copilot Chat: open panel and pre-fill query
    await vscode.commands.executeCommand('github.copilot.chat.open', { query: prompt });
    return { target: 'copilot', success: true, method: 'github.copilot.chat.open' };
  }

  private async _sendToVscodeChat(prompt: string): Promise<SendResult> {
    // VS Code built-in chat (1.90+)
    await vscode.commands.executeCommand('workbench.action.chat.open', { query: prompt });
    return { target: 'vscode-chat', success: true, method: 'workbench.action.chat.open' };
  }

  private async _copyToClipboard(prompt: string): Promise<SendResult> {
    await vscode.env.clipboard.writeText(prompt);
    void vscode.window.showInformationMessage(
      '$(zap) PromptPilot: Optimized prompt copied to clipboard.',
      'Dismiss',
    );
    return { target: 'clipboard', success: true, method: 'clipboard' };
  }
}

/** Singleton — one detection result per session. */
export const aiToolSender = new AiToolSender();
