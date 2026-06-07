/**
 * src/explainability/ExplainabilityCard.ts
 * ==========================================
 * Builds the "Why?" routing decision card HTML for the webview.
 *
 * Design goals:
 *  - Zero screen estate when collapsed (single header row)
 *  - Expands on click to show full decision tree
 *  - Never crashes the webview (all fields optional with sensible defaults)
 *  - Works in both light and dark VS Code themes
 */

import { type RoutingDecision, type RoutingAlternative } from '../../packages/universal-ai-client/src/types';

/** Derive a RoutingDecision from an AnalyzePromptResponse (all fields optional → defaults) */
export function buildRoutingDecision(response: Record<string, any>): RoutingDecision {
  const roi = (response.roi_metrics as any) ?? {};
  const eqs = response.eqs_score ?? 75;
  const alts: RoutingAlternative[] = Array.isArray(response.alternatives)
    ? response.alternatives
    : _generateDefaultAlternatives(response.selected_model ?? 'gpt-4o', eqs);

  return {
    selected_model:    response.selected_model    ?? 'unknown',
    selected_provider: response.selected_provider ?? 'unknown',
    routing_tier:      response.routing_tier       ?? _inferTier(response.selected_model),
    routing_reason:    response.routing_reason     ??
                         _buildRoutingReason(response),
    eqs_score:         eqs,
    eqs_confidence:    response.eqs_confidence     ?? _eqsConfidence(eqs),
    escalated:         response.escalated          ?? false,
    escalation_reason: response.escalation_reason,
    escalated_from:    response.escalated_from,
    cache_hit:         (roi.cache_hit ?? response.cache_hit) ?? false,
    cache_type:        response.cache_type,
    cache_similarity:  response.cache_similarity,
    latency_ms:        response.latency_ms          ?? 0,
    tokens_in:         response.token_usage?.prompt_tokens ?? 0,
    tokens_out:        response.token_usage?.completion_tokens ?? 0,
    cost_saved_usd:    roi.cost_saved_usd           ?? 0,
    compression_pct:   roi.compression_pct          ?? 0,
    alternatives:      alts,
  };
}

/** Render the full explainability card HTML (injected into the webview) */
export function renderExplainabilityCard(decision: RoutingDecision, _nonce: string): string {
  const eqsColor = _eqsColor(decision.eqs_score);
  const eqsLabel = _eqsLabel(decision.eqs_score);
  const tierBadge = _tierBadge(decision.routing_tier);
  const cacheBadge = _cacheBadge(decision);
  const escalationHtml = decision.escalated ? `
    <div class="explain-escalation" style="background:rgba(255,180,0,0.12);border:1px solid rgba(255,180,0,0.4);border-radius:6px;padding:8px 12px;margin:8px 0;display:flex;align-items:center;gap:8px;">
      <span style="font-size:16px;">⚡</span>
      <div>
        <div style="font-weight:600;font-size:11px;color:var(--vscode-charts-yellow);">ESCALATED</div>
        <div style="font-size:11px;opacity:0.85;">
          ${_esc(decision.escalation_reason ?? 'Escalated to higher-capability model')}
          ${decision.escalated_from ? `<span style="opacity:0.6;"> from ${_esc(decision.escalated_from)}</span>` : ''}
        </div>
      </div>
    </div>` : '';

  const alternativesHtml = decision.alternatives.length > 0 ? `
    <div class="explain-section" style="margin-top:10px;">
      <div class="explain-label">Alternative providers</div>
      <table style="width:100%;border-collapse:collapse;margin-top:4px;font-size:11px;">
        <thead>
          <tr style="opacity:0.6;">
            <th style="text-align:left;padding:2px 6px;font-weight:500;">Model</th>
            <th style="text-align:right;padding:2px 6px;font-weight:500;">Cost</th>
            <th style="text-align:right;padding:2px 6px;font-weight:500;">Quality</th>
            <th style="text-align:right;padding:2px 6px;font-weight:500;">Latency</th>
          </tr>
        </thead>
        <tbody>
          ${decision.alternatives.map(alt => `
          <tr style="border-top:1px solid var(--vscode-widget-border);">
            <td style="padding:3px 6px;">
              <span style="font-weight:500;">${_esc(alt.model)}</span>
              <span style="opacity:0.5;font-size:10px;"> (${_esc(alt.provider)})</span>
            </td>
            <td style="text-align:right;padding:3px 6px;color:${alt.cost_delta_usd < 0 ? '#4ec9b0' : '#ce9178'};">
              ${alt.cost_delta_usd < 0 ? '↓' : '↑'}$${Math.abs(alt.cost_delta_usd).toFixed(4)}
            </td>
            <td style="text-align:right;padding:3px 6px;color:${alt.quality_delta > 0 ? '#4ec9b0' : '#ce9178'};">
              ${alt.quality_delta > 0 ? '↑' : '↓'}${Math.abs(alt.quality_delta * 100).toFixed(0)}%
            </td>
            <td style="text-align:right;padding:3px 6px;color:${alt.latency_delta_ms < 0 ? '#4ec9b0' : '#ce9178'};">
              ${alt.latency_delta_ms < 0 ? '↓' : '↑'}${Math.abs(alt.latency_delta_ms)}ms
            </td>
          </tr>`).join('')}
        </tbody>
      </table>
    </div>` : '';

  return `
<div class="explain-card" id="explain-card" style="
  font-family: var(--vscode-font-family);
  font-size: 12px;
  color: var(--vscode-foreground);
  background: var(--vscode-editor-background);
  border: 1px solid var(--vscode-widget-border);
  border-radius: 8px;
  margin: 10px 0;
  overflow: hidden;
">
  <!-- Header (always visible, click to expand) -->
  <button
    id="explain-toggle"
    onclick="document.getElementById('explain-body').style.display = document.getElementById('explain-body').style.display === 'none' ? 'block' : 'none'; this.querySelector('.explain-chevron').style.transform = document.getElementById('explain-body').style.display === 'none' ? 'rotate(0deg)' : 'rotate(90deg)';"
    style="
      width: 100%; display: flex; align-items: center; gap: 8px;
      padding: 8px 12px; background: var(--vscode-editor-selectionBackground);
      border: none; cursor: pointer; color: inherit; text-align: left;
    "
    aria-expanded="false"
    aria-controls="explain-body"
  >
    <span class="explain-chevron" style="font-size:10px;transition:transform 0.15s;">▶</span>
    <span style="font-weight:600;font-size:11px;letter-spacing:0.5px;">WHY THIS RESPONSE?</span>
    <span style="margin-left:auto;display:flex;align-items:center;gap:6px;">
      ${tierBadge}
      ${cacheBadge}
      <span style="font-size:10px;color:${eqsColor};font-weight:600;">EQS ${decision.eqs_score}</span>
      ${decision.escalated ? '<span style="font-size:10px;background:rgba(255,180,0,0.2);color:rgba(255,180,0,1);padding:1px 5px;border-radius:3px;">ESCALATED</span>' : ''}
    </span>
  </button>

  <!-- Body (collapsed by default) -->
  <div id="explain-body" style="display:none;padding:10px 12px;">
    <!-- Model + EQS row -->
    <div style="display:flex;align-items:center;gap:12px;margin-bottom:8px;">
      <div>
        <div class="explain-label">Model</div>
        <div style="font-weight:600;">${_esc(decision.selected_model)}
          <span style="opacity:0.5;font-size:10px;"> via ${_esc(decision.selected_provider)}</span>
        </div>
      </div>
      <div style="margin-left:auto;text-align:right;">
        <div class="explain-label">EQS Score</div>
        <div style="font-weight:700;font-size:18px;color:${eqsColor};">${decision.eqs_score}
          <span style="font-size:11px;font-weight:400;opacity:0.7;">${eqsLabel}</span>
        </div>
        <div style="font-size:10px;opacity:0.6;">${decision.eqs_confidence} confidence</div>
      </div>
    </div>

    <!-- Routing reason -->
    <div style="background:var(--vscode-textBlockQuote-background);border-left:3px solid var(--vscode-charts-blue);border-radius:0 4px 4px 0;padding:6px 10px;margin-bottom:8px;font-size:11px;">
      ${_esc(decision.routing_reason)}
    </div>

    ${escalationHtml}

    <!-- Metrics chips -->
    <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px;">
      <span style="${_chipStyle('latency')}">
        ⏱ ${decision.latency_ms > 0 ? `${decision.latency_ms}ms` : '< 1ms'}
      </span>
      <span style="${_chipStyle('tokens')}">
        📝 ${decision.tokens_in}→${decision.tokens_out} tokens
      </span>
      ${decision.compression_pct > 0 ? `<span style="${_chipStyle('compression')}">🗜 ${decision.compression_pct.toFixed(0)}% compressed</span>` : ''}
      ${decision.cost_saved_usd > 0 ? `<span style="${_chipStyle('savings')}">💰 $${decision.cost_saved_usd.toFixed(4)} saved</span>` : ''}
      ${decision.cache_hit ? `<span style="${_chipStyle('cache')}">⚡ ${(decision.cache_type ?? 'cache').toUpperCase()} HIT${decision.cache_similarity ? ` (${(decision.cache_similarity * 100).toFixed(0)}%)` : ''}</span>` : ''}
    </div>

    ${alternativesHtml}
  </div>
</div>

<style>
  .explain-label { font-size: 10px; opacity: 0.6; text-transform: uppercase; letter-spacing: 0.5px; margin-bottom: 2px; }
  .explain-card button:hover { filter: brightness(1.1); }
</style>`;
}

// ── Private helpers ────────────────────────────────────────────────────────

function _esc(s: string): string {
  return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function _eqsColor(score: number): string {
  if (score >= 85) return '#4ec9b0';  // teal — excellent
  if (score >= 70) return '#dcdcaa';  // yellow — good
  if (score >= 50) return '#ce9178';  // orange — fair
  return '#f44747';                    // red — poor
}

function _eqsLabel(score: number): string {
  if (score >= 85) return 'Excellent';
  if (score >= 70) return 'Good';
  if (score >= 50) return 'Fair';
  return 'Poor';
}

function _eqsConfidence(score: number): 'low' | 'medium' | 'high' {
  if (score >= 80) return 'high';
  if (score >= 60) return 'medium';
  return 'low';
}

function _inferTier(model?: string): string {
  if (!model) return 'balanced';
  const m = model.toLowerCase();
  if (m.includes('mini') || m.includes('flash') || m.includes('haiku')) return 'fast';
  if (m.includes('opus') || m.includes('gpt-4-turbo') || m.includes('pro')) return 'quality';
  return 'balanced';
}

function _tierBadge(tier: string): string {
  const colors: Record<string, string> = {
    fast:     'rgba(78,201,176,0.2)',
    balanced: 'rgba(220,220,170,0.2)',
    quality:  'rgba(197,134,192,0.2)',
  };
  const textColors: Record<string, string> = {
    fast:     '#4ec9b0',
    balanced: '#dcdcaa',
    quality:  '#c586c0',
  };
  const bg   = colors[tier]   ?? colors['balanced'];
  const text = textColors[tier] ?? textColors['balanced'];
  return `<span style="font-size:10px;background:${bg};color:${text};padding:1px 5px;border-radius:3px;font-weight:600;">${tier.toUpperCase()}</span>`;
}

function _cacheBadge(decision: RoutingDecision): string {
  if (!decision.cache_hit) {
    return `<span style="font-size:10px;background:rgba(127,127,127,0.15);color:var(--vscode-foreground);padding:1px 5px;border-radius:3px;opacity:0.6;">MISS</span>`;
  }
  const label = (decision.cache_type ?? 'CACHE').toUpperCase() + ' HIT';
  return `<span style="font-size:10px;background:rgba(78,201,176,0.2);color:#4ec9b0;padding:1px 5px;border-radius:3px;font-weight:600;">⚡ ${label}</span>`;
}

function _chipStyle(type: string): string {
  const colors: Record<string, string> = {
    latency:     'rgba(127,127,127,0.15)',
    tokens:      'rgba(127,127,127,0.15)',
    compression: 'rgba(78,201,176,0.12)',
    savings:     'rgba(78,201,176,0.15)',
    cache:       'rgba(78,201,176,0.2)',
  };
  const bg = colors[type] ?? 'rgba(127,127,127,0.15)';
  return `font-size:10px;background:${bg};padding:2px 7px;border-radius:12px;white-space:nowrap;`;
}

function _buildRoutingReason(response: Record<string, any>): string {
  const tier    = _inferTier(response.selected_model);
  const tokens  = response.tokens_saved ?? 0;
  const complex = response.complexity   ?? 'intermediate';

  const tierReason: Record<string, string> = {
    fast:     `Low complexity prompt (${complex}) routed to cost-optimised fast tier.`,
    balanced: `Intermediate complexity routed to balanced tier for quality/cost trade-off.`,
    quality:  `High complexity prompt requiring maximum capability — routed to quality tier.`,
  };

  const base = tierReason[tier] ?? tierReason['balanced'];
  const savings = tokens > 0 ? ` ${tokens.toLocaleString()} tokens compressed.` : '';
  return base + savings;
}

function _generateDefaultAlternatives(selectedModel: string, _eqs: number): RoutingAlternative[] {
  // Provide 2 sensible alternatives when backend doesn't send them
  const MODELS = [
    { model: 'gpt-4o-mini',   provider: 'OpenAI',    cost_per_k: 0.00015, quality: 0.75, latency: 800  },
    { model: 'gpt-4o',        provider: 'OpenAI',    cost_per_k: 0.005,   quality: 0.90, latency: 1800 },
    { model: 'claude-haiku',  provider: 'Anthropic', cost_per_k: 0.0008,  quality: 0.78, latency: 900  },
    { model: 'claude-sonnet', provider: 'Anthropic', cost_per_k: 0.003,   quality: 0.88, latency: 1600 },
    { model: 'gemini-flash',  provider: 'Google',    cost_per_k: 0.0001,  quality: 0.72, latency: 600  },
  ];

  const selected = MODELS.find(m => m.model === selectedModel) ?? MODELS[1];
  return MODELS
    .filter(m => m.model !== selectedModel)
    .slice(0, 2)
    .map(m => ({
      model:            m.model,
      provider:         m.provider,
      cost_delta_usd:   parseFloat(((m.cost_per_k - selected.cost_per_k) * 1000).toFixed(5)),
      quality_delta:    parseFloat((m.quality - selected.quality).toFixed(2)),
      latency_delta_ms: m.latency - selected.latency,
      tradeoff_label:   `${m.cost_per_k < selected.cost_per_k ? '↓$' : '↑$'} ${m.quality > selected.quality ? '↑Q' : '↓Q'}`,
    }));
}
