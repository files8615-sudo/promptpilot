/**
 * ui/ContextHeatmapView.ts
 * ─────────────────────────
 * WebView panel showing file relevance as a heatmap bar chart.
 * Displays included, compressed, and excluded files with WHY annotations.
 */
import * as vscode from 'vscode';

import type { PipelineResult } from '../pipeline/PipelineOrchestrator';
import type { ContextFile } from '../pipeline/ContextEngine';

export class ContextHeatmapView {
  private static readonly PANEL_ID = 'promptpilot.contextHeatmap';
  private _panel: vscode.WebviewPanel | null = null;

  show(result: PipelineResult): void {
    if (this._panel) {
      this._panel.reveal(vscode.ViewColumn.Beside);
    } else {
      this._panel = vscode.window.createWebviewPanel(
        ContextHeatmapView.PANEL_ID,
        '✦ PromptPilot — Context Heatmap',
        vscode.ViewColumn.Beside,
        { enableScripts: true, retainContextWhenHidden: true },
      );
      this._panel.onDidDispose(() => { this._panel = null; });
    }
    this._panel.webview.html = this._buildHtml(result);
  }

  private _buildHtml(result: PipelineResult): string {
    const { contextPlan, intent, costEstimate } = result._internal;
    const { files, totalTokens, budget, reductionPercent, skippedFiles, referencedFiles } = contextPlan;

    const maxScore = Math.max(...files.map((f: ContextFile) => f.node.relevanceScore), 0.01);

    const fileRows = files.map((cf: ContextFile) => {
      const barWidth = Math.round((cf.node.relevanceScore / maxScore) * 100);
      const statusColor: Record<string, string> = {
        FULL: '#22c55e',
        COMPRESSED: '#f59e0b',
        SIGNATURES_ONLY: '#f97316',
        REFERENCED: '#6b7280',
      };
      const statusLabel: Record<string, string> = {
        FULL: 'Full',
        COMPRESSED: 'Compressed',
        SIGNATURES_ONLY: 'Signatures',
        REFERENCED: 'Reference',
      };
      const color = statusColor[cf.status] ?? '#6b7280';
      const label = statusLabel[cf.status] ?? cf.status;

      return `
        <tr class="file-row">
          <td class="filename" title="${cf.node.path}">${cf.node.path.split('/').pop()}</td>
          <td class="bar-cell">
            <div class="bar-bg">
              <div class="bar-fill" style="width:${barWidth}%;background:${color}"></div>
            </div>
          </td>
          <td class="score">${Math.round(cf.node.relevanceScore * 100)}%</td>
          <td class="status" style="color:${color}">${label}</td>
          <td class="tokens">${cf.actualTokens.toLocaleString()} tk</td>
          <td class="reason">${cf.selectionReason}</td>
        </tr>`;
    }).join('');

    const refList = referencedFiles.length > 0
      ? `<p class="ref-list">Referenced only: ${referencedFiles.map((f: string) => `<code>${f.split('/').pop()}</code>`).join(', ')}</p>`
      : '';

    return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>PromptPilot Context Heatmap</title>
<style>
  :root { --bg: #0d1117; --surface: #161b22; --border: #30363d; --text: #e6edf3; --muted: #8b949e; --green: #22c55e; --amber: #f59e0b; --blue: #58a6ff; }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: var(--bg); color: var(--text); font-family: -apple-system, 'Segoe UI', sans-serif; font-size: 13px; padding: 16px; }
  .header { display: flex; align-items: center; gap: 12px; margin-bottom: 20px; }
  .logo { font-size: 20px; font-weight: 700; background: linear-gradient(135deg, #58a6ff, #22c55e); -webkit-background-clip: text; -webkit-text-fill-color: transparent; }
  .stats { display: flex; gap: 16px; flex-wrap: wrap; margin-bottom: 20px; }
  .stat { background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 10px 16px; }
  .stat-label { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; }
  .stat-value { font-size: 20px; font-weight: 700; margin-top: 2px; }
  .stat-value.green { color: var(--green); }
  .stat-value.blue { color: var(--blue); }
  .intent-badge { display: inline-flex; align-items: center; gap: 6px; background: #1f2937; border: 1px solid var(--border); border-radius: 20px; padding: 4px 12px; font-size: 12px; margin-bottom: 16px; }
  .intent-type { color: var(--blue); font-weight: 600; }
  table { width: 100%; border-collapse: collapse; }
  th { text-align: left; padding: 8px 10px; color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; border-bottom: 1px solid var(--border); }
  .file-row { border-bottom: 1px solid #1c2128; }
  .file-row:hover { background: var(--surface); }
  td { padding: 8px 10px; vertical-align: middle; }
  .filename { font-family: 'JetBrains Mono', 'Consolas', monospace; font-size: 12px; max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .bar-cell { width: 200px; }
  .bar-bg { background: #1c2128; border-radius: 4px; height: 8px; width: 100%; }
  .bar-fill { height: 8px; border-radius: 4px; transition: width 0.3s; }
  .score { width: 50px; text-align: right; font-variant-numeric: tabular-nums; font-weight: 600; }
  .status { width: 90px; font-size: 11px; font-weight: 600; }
  .tokens { width: 80px; text-align: right; color: var(--muted); font-variant-numeric: tabular-nums; font-size: 12px; }
  .reason { color: var(--muted); font-size: 11px; max-width: 300px; }
  .ref-list { color: var(--muted); font-size: 12px; margin-top: 16px; padding: 10px; background: var(--surface); border-radius: 6px; }
  .ref-list code { color: var(--amber); }
  .section-title { font-size: 12px; font-weight: 600; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; margin: 16px 0 8px; }
  .skipped { color: var(--muted); font-size: 12px; margin-top: 12px; }
</style>
</head>
<body>
  <div class="header">
    <span class="logo">✦ PromptPilot</span>
    <span style="color:var(--muted)">Context Heatmap</span>
  </div>

  <div class="intent-badge">
    <span>Intent:</span>
    <span class="intent-type">${intent.type}</span>
    <span style="color:var(--muted)">·</span>
    <span style="color:var(--muted)">${intent.language ?? 'unknown'}</span>
    ${intent.framework ? `<span style="color:var(--muted)">·</span><span style="color:var(--muted)">${intent.framework}</span>` : ''}
    <span style="color:var(--muted)">·</span>
    <span style="color:var(--green)">${Math.round(intent.confidence * 100)}% confidence</span>
  </div>

  <div class="stats">
    <div class="stat">
      <div class="stat-label">Context Reduction</div>
      <div class="stat-value green">${reductionPercent}%</div>
    </div>
    <div class="stat">
      <div class="stat-label">Files Included</div>
      <div class="stat-value blue">${files.length}</div>
    </div>
    <div class="stat">
      <div class="stat-label">Token Budget Used</div>
      <div class="stat-value">${totalTokens.toLocaleString()} / ${budget.toLocaleString()}</div>
    </div>
    <div class="stat">
      <div class="stat-label">Efficiency Grade</div>
      <div class="stat-value green">${costEstimate.grade}</div>
    </div>
    <div class="stat">
      <div class="stat-label">Cost</div>
      <div class="stat-value">$${costEstimate.optimized.costUsd.toFixed(4)}</div>
    </div>
    <div class="stat">
      <div class="stat-label">Savings</div>
      <div class="stat-value green">${costEstimate.savings.costPercent}%</div>
    </div>
  </div>

  <div class="section-title">Selected Context</div>
  <table>
    <thead>
      <tr>
        <th>File</th><th>Relevance</th><th>Score</th><th>Status</th><th>Tokens</th><th>Why Selected</th>
      </tr>
    </thead>
    <tbody>${fileRows}</tbody>
  </table>
  ${refList}
  ${skippedFiles > 0 ? `<p class="skipped">⊘ ${skippedFiles} files below relevance threshold — not included</p>` : ''}
</body>
</html>`;
  }
}

export const contextHeatmapView = new ContextHeatmapView();
