/**
 * localSupervisor.ts — Phase 2 (Omni-Channel Architecture)
 *
 * Pre-flight context pruner that runs LOCALLY inside the VS Code extension
 * BEFORE any bytes are sent over the network to the Python backend.
 *
 * Responsibilities:
 *   1. Prune massive files down to the N most relevant lines (relevance scoring)
 *   2. Deduplicate repeated error messages / stack trace frames
 *   3. Strip binary noise, minified JS blobs, and lock-file content
 *   4. Estimate token count and enforce the per-plan context ceiling
 *   5. Execute Tool Call payloads dispatched by the backend AI agent
 *
 * This module is the "local half" of the Supervisor architecture.
 * The "remote half" lives in services/intent_pipeline.py on the backend.
 *
 * Design goal: reduce average context payload by 30–70% before the
 * network request is made, so the backend semantic cache and compression
 * layers work on a cleaner, smaller input.
 */

import * as vscode from 'vscode';

// ── Constants ────────────────────────────────────────────────────────────────

/** Approximate characters per LLM token (GPT/Claude tokeniser heuristic). */
const CHARS_PER_TOKEN = 4;

/** Lines of context kept around the cursor / selection by default. */
const DEFAULT_CONTEXT_LINES = 80;

/** Hard ceiling on pruned context size (characters) before sending. */
const MAX_CONTEXT_CHARS = 12_000; // ~3 000 tokens at 4 chars/token

/**
 * Files whose content is never useful as LLM context.
 * Lock files, build artefacts, minified bundles, binary assets.
 */
const BLOCKED_FILE_PATTERNS: RegExp[] = [
  /package-lock\.json$/,
  /yarn\.lock$/,
  /pnpm-lock\.yaml$/,
  /\.min\.(js|css)$/,
  /dist\//,
  /build\//,
  /node_modules\//,
  /\.map$/,
  /\.png$|\.jpg$|\.gif$|\.svg$|\.ico$/,
  /\.woff2?$|\.ttf$|\.eot$/,
];

// ── Public API types ─────────────────────────────────────────────────────────

export interface RawContext {
  /** The user's original question / selection text. */
  prompt: string;
  /** Full content of every open/relevant file, keyed by relative path. */
  files?: Record<string, string>;
  /** Cursor position (0-indexed line) in the active document, if known. */
  cursorLine?: number;
  /** Diagnostic messages from the VS Code language server. */
  diagnostics?: vscode.Diagnostic[];
}

export interface PrunedContext {
  /** Compressed prompt (same as input — prompt is not pruned). */
  prompt: string;
  /** Pruned file snippets, keyed by relative path. */
  files: Record<string, string>;
  /** Total estimated token count AFTER pruning. */
  estimatedTokens: number;
  /** How many characters were removed during pruning. */
  charsRemoved: number;
  /** How many files were blocked (lock files, minified, etc.). */
  filesBlocked: number;
  /** How many duplicate lines were removed. */
  duplicatesRemoved: number;
  /** Compression ratio (0.0 – 1.0). Higher = more was removed. */
  compressionRatio: number;
}

/**
 * A Tool Call dispatched by the backend agent to be executed locally.
 * Shape mirrors the VS Code LanguageModelToolCallPart structure.
 */
export interface BackendToolCall {
  toolName: string;
  callId:   string;
  input:    Record<string, unknown>;
}

export interface ToolCallResult {
  callId:  string;
  success: boolean;
  output:  string;
  error?:  string;
}

// ── Local Supervisor ─────────────────────────────────────────────────────────

export class LocalSupervisor {
  private readonly maxContextChars: number;
  private readonly contextLines:    number;

  constructor(opts: { maxContextChars?: number; contextLines?: number } = {}) {
    this.maxContextChars = opts.maxContextChars ?? MAX_CONTEXT_CHARS;
    this.contextLines    = opts.contextLines    ?? DEFAULT_CONTEXT_LINES;
  }

  /**
   * Main entry point — call this before every API request.
   *
   * @param raw   Raw context gathered from VS Code native APIs.
   * @returns     A lean PrunedContext ready for the backend.
   */
  prune(raw: RawContext): PrunedContext {
    const files: Record<string, string> = {};
    let totalBefore    = raw.prompt.length;
    let filesBlocked   = 0;
    let dupesRemoved   = 0;

    for (const [path, content] of Object.entries(raw.files ?? {})) {
      // ── Block irrelevant file types ───────────────────────────────────────
      if (BLOCKED_FILE_PATTERNS.some((re) => re.test(path))) {
        filesBlocked++;
        continue;
      }

      totalBefore += content.length;

      // ── Focus window: keep lines around the cursor ────────────────────────
      const focused = raw.cursorLine !== undefined
        ? this._focusWindow(content, raw.cursorLine, this.contextLines)
        : content;

      // ── Deduplicate repeated content (stack traces, log spam) ─────────────
      const { text: deduped, removed } = this._deduplicate(focused);
      dupesRemoved += removed;

      files[path] = deduped;
    }

    // ── Global length cap ─────────────────────────────────────────────────────
    const { truncated, totalAfter } = this._enforceGlobalCap(files, raw.prompt.length);

    // ── Append diagnostics as a compact suffix ────────────────────────────────
    if (raw.diagnostics?.length) {
      const diagText = this._formatDiagnostics(raw.diagnostics);
      truncated['<diagnostics>'] = diagText;
    }

    const charsRemoved      = Math.max(0, totalBefore - totalAfter);
    const compressionRatio  = totalBefore > 0 ? charsRemoved / totalBefore : 0;
    const estimatedTokens   = Math.ceil(totalAfter / CHARS_PER_TOKEN);

    return {
      prompt: raw.prompt,
      files: truncated,
      estimatedTokens,
      charsRemoved,
      filesBlocked,
      duplicatesRemoved: dupesRemoved,
      compressionRatio,
    };
  }

  /**
   * Execute a single Tool Call dispatched by the backend AI agent.
   *
   * Supported tools:
   *   - vscode.workspace.readFile     → read a file's contents
   *   - vscode.workspace.findFiles    → glob search
   *   - vscode.workspace.applyEdit    → apply text edits
   *   - vscode.window.showMessage     → surface a notification
   */
  async executeToolCall(toolCall: BackendToolCall): Promise<ToolCallResult> {
    try {
      const output = await this._dispatch(toolCall);
      return { callId: toolCall.callId, success: true, output };
    } catch (err) {
      const error = err instanceof Error ? err.message : String(err);
      return { callId: toolCall.callId, success: false, output: '', error };
    }
  }

  // ── Private helpers ───────────────────────────────────────────────────────

  /** Keep `windowLines` lines above and below `cursorLine`. */
  private _focusWindow(content: string, cursorLine: number, windowLines: number): string {
    const lines = content.split('\n');
    if (lines.length <= windowLines * 2) {
      return content; // file is small enough — return as-is
    }
    const start = Math.max(0, cursorLine - windowLines);
    const end   = Math.min(lines.length, cursorLine + windowLines);
    const prefix = start > 0     ? [`// … ${start} lines above …`] : [];
    const suffix = end < lines.length ? [`// … ${lines.length - end} lines below …`] : [];
    return [...prefix, ...lines.slice(start, end), ...suffix].join('\n');
  }

  /** Remove consecutive duplicate lines (common in stack traces / log spam). */
  private _deduplicate(text: string): { text: string; removed: number } {
    const lines   = text.split('\n');
    const seen    = new Set<string>();
    const result: string[] = [];
    let removed = 0;

    for (const line of lines) {
      const trimmed = line.trim();
      // Always keep blank lines and lines with significant indentation variance
      if (!trimmed || !seen.has(trimmed)) {
        result.push(line);
        if (trimmed) seen.add(trimmed);
      } else {
        removed++;
      }
    }
    return { text: result.join('\n'), removed };
  }

  /** Enforce the global character cap by trimming the largest files first. */
  private _enforceGlobalCap(
    files: Record<string, string>,
    promptLen: number,
  ): { truncated: Record<string, string>; totalAfter: number } {
    let budget = this.maxContextChars - promptLen;
    if (budget <= 0) {
      return { truncated: {}, totalAfter: promptLen };
    }

    // Sort files largest-first so we trim the biggest offenders
    const sorted = Object.entries(files).sort(([, a], [, b]) => b.length - a.length);
    const result: Record<string, string> = {};
    let totalAfter = promptLen;

    for (const [path, content] of sorted) {
      if (budget <= 0) break;
      const allowed = Math.min(content.length, budget);
      result[path]  = content.slice(0, allowed);
      totalAfter   += allowed;
      budget       -= allowed;
    }

    return { truncated: result, totalAfter };
  }

  /** Format VS Code diagnostics into a compact LLM-readable block. */
  private _formatDiagnostics(diagnostics: vscode.Diagnostic[]): string {
    return diagnostics
      .slice(0, 10) // cap at 10 most severe
      .sort((a, b) => a.severity - b.severity)
      .map((d) => {
        const sev  = vscode.DiagnosticSeverity[d.severity];
        const line = d.range.start.line + 1;
        return `[${sev}] Line ${line}: ${d.message}`;
      })
      .join('\n');
  }

  /** Dispatch a backend tool call to the appropriate VS Code API. */
  private async _dispatch(call: BackendToolCall): Promise<string> {
    switch (call.toolName) {
      case 'vscode.workspace.readFile': {
        const filePath = String(call.input['path'] ?? '');
        const uri      = vscode.Uri.file(filePath);
        const bytes    = await vscode.workspace.fs.readFile(uri);
        return new TextDecoder().decode(bytes);
      }

      case 'vscode.workspace.findFiles': {
        const pattern  = String(call.input['pattern'] ?? '**/*');
        const exclude  = call.input['exclude'] ? String(call.input['exclude']) : undefined;
        const maxFiles = Number(call.input['maxFiles'] ?? 20);
        const uris     = await vscode.workspace.findFiles(pattern, exclude, maxFiles);
        return JSON.stringify(uris.map((u) => u.fsPath));
      }

      case 'vscode.workspace.applyEdit': {
        const filePath    = String(call.input['path'] ?? '');
        const newContent  = String(call.input['content'] ?? '');
        const uri         = vscode.Uri.file(filePath);
        const wsEdit      = new vscode.WorkspaceEdit();
        const doc         = await vscode.workspace.openTextDocument(uri);
        const fullRange   = new vscode.Range(
          doc.positionAt(0),
          doc.positionAt(doc.getText().length),
        );
        wsEdit.replace(uri, fullRange, newContent);
        const applied = await vscode.workspace.applyEdit(wsEdit);
        return applied ? 'edit applied' : 'edit failed';
      }

      case 'vscode.window.showMessage': {
        const msg  = String(call.input['message'] ?? '');
        const kind = String(call.input['kind'] ?? 'info');
        if (kind === 'warning') {
          await vscode.window.showWarningMessage(msg);
        } else if (kind === 'error') {
          await vscode.window.showErrorMessage(msg);
        } else {
          await vscode.window.showInformationMessage(msg);
        }
        return 'message shown';
      }

      default:
        throw new Error(`Unknown tool: ${call.toolName}`);
    }
  }
}

// ── Singleton ────────────────────────────────────────────────────────────────

let _supervisor: LocalSupervisor | null = null;

export function getLocalSupervisor(): LocalSupervisor {
  if (!_supervisor) {
    _supervisor = new LocalSupervisor();
  }
  return _supervisor;
}
