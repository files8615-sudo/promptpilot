/**
 * PromptPilot — Local Cost Estimator
 * Static pricing table (no network calls). All estimates are approximate.
 * Prices per 1M tokens, USD. Last updated: 2025-07.
 */

// ── Pricing Table ─────────────────────────────────────────────────────────────

export const PROVIDERS = {
  "gpt-4o": {
    label: "GPT-4o",
    provider: "OpenAI",
    inputPer1M: 5.00,
    outputPer1M: 15.00,
    avgLatencyMs: 2800,
    qualityScore: 95,
    icon: "🤖",
    color: "#10a37f",
  },
  "gpt-4o-mini": {
    label: "GPT-4o Mini",
    provider: "OpenAI",
    inputPer1M: 0.15,
    outputPer1M: 0.60,
    avgLatencyMs: 800,
    qualityScore: 82,
    icon: "🤖",
    color: "#10a37f",
  },
  "gpt-4.1": {
    label: "GPT-4.1",
    provider: "OpenAI",
    inputPer1M: 2.00,
    outputPer1M: 8.00,
    avgLatencyMs: 2200,
    qualityScore: 96,
    icon: "🤖",
    color: "#10a37f",
  },
  "claude-sonnet-4": {
    label: "Claude Sonnet 4",
    provider: "Anthropic",
    inputPer1M: 3.00,
    outputPer1M: 15.00,
    avgLatencyMs: 2500,
    qualityScore: 94,
    icon: "🎭",
    color: "#cc785c",
  },
  "claude-haiku-3.5": {
    label: "Claude Haiku 3.5",
    provider: "Anthropic",
    inputPer1M: 0.80,
    outputPer1M: 4.00,
    avgLatencyMs: 600,
    qualityScore: 78,
    icon: "🎭",
    color: "#cc785c",
  },
  "gemini-1.5-pro": {
    label: "Gemini 1.5 Pro",
    provider: "Google",
    inputPer1M: 1.25,
    outputPer1M: 5.00,
    avgLatencyMs: 2000,
    qualityScore: 90,
    icon: "✨",
    color: "#4285f4",
  },
  "gemini-1.5-flash": {
    label: "Gemini 1.5 Flash",
    provider: "Google",
    inputPer1M: 0.075,
    outputPer1M: 0.30,
    avgLatencyMs: 500,
    qualityScore: 80,
    icon: "✨",
    color: "#4285f4",
  },
  "gemini-2.0-flash": {
    label: "Gemini 2.0 Flash",
    provider: "Google",
    inputPer1M: 0.10,
    outputPer1M: 0.40,
    avgLatencyMs: 450,
    qualityScore: 85,
    icon: "✨",
    color: "#4285f4",
  },
  "deepseek-v3": {
    label: "DeepSeek-V3",
    provider: "DeepSeek",
    inputPer1M: 0.27,
    outputPer1M: 1.10,
    avgLatencyMs: 1200,
    qualityScore: 88,
    icon: "🔵",
    color: "#4f8ef7",
  },
  "deepseek-r1": {
    label: "DeepSeek-R1",
    provider: "DeepSeek",
    inputPer1M: 0.55,
    outputPer1M: 2.19,
    avgLatencyMs: 3500,
    qualityScore: 92,
    icon: "🔵",
    color: "#4f8ef7",
  },
  "grok-3": {
    label: "Grok-3",
    provider: "xAI",
    inputPer1M: 3.00,
    outputPer1M: 15.00,
    avgLatencyMs: 2200,
    qualityScore: 88,
    icon: "⚡",
    color: "#1da1f2",
  },
  "llama-3.1-70b": {
    label: "Llama 3.1 70B",
    provider: "Meta (via Groq)",
    inputPer1M: 0.59,
    outputPer1M: 0.79,
    avgLatencyMs: 700,
    qualityScore: 82,
    icon: "🦙",
    color: "#0064e0",
  },
};

// ── Current site → default provider mapping ───────────────────────────────────

const SITE_DEFAULT_PROVIDER = {
  "chatgpt.com": "gpt-4o",
  "claude.ai": "claude-sonnet-4",
  "gemini.google.com": "gemini-1.5-pro",
  "x.com": "grok-3",
  "grok.com": "grok-3",
  "chat.deepseek.com": "deepseek-v3",
  "perplexity.ai": "gpt-4o",
  "openrouter.ai": "gpt-4o",
};

// ── Token estimation ──────────────────────────────────────────────────────────

/** Rough token count: ~4 chars per token (cl100k approximation) */
export function estimateInputTokens(text) {
  if (!text) return 0;
  return Math.ceil(text.length / 4);
}

/**
 * Estimate output tokens based on prompt characteristics.
 * Heuristic: prompts asking for long-form content → 4x input; short → 2x; code → 3x.
 */
export function estimateOutputTokens(text, inputTokens) {
  const lower = (text || "").toLowerCase();
  const isCodeRequest = /\b(code|function|class|script|implement|program)\b/.test(lower);
  const isLongForm = /\b(essay|article|report|story|write about|explain in detail)\b/.test(lower);
  const isShortForm = /\b(summarize|in one sentence|briefly|tldr|one word|yes or no)\b/.test(lower);

  if (isShortForm)   return Math.round(inputTokens * 0.5);
  if (isCodeRequest) return Math.round(inputTokens * 3.5);
  if (isLongForm)    return Math.round(inputTokens * 4.0);
  return Math.round(inputTokens * 2.5);
}

/** Format cost in USD, avoid false precision */
function formatCost(usd) {
  if (usd < 0.001)  return `< $0.001`;
  if (usd < 0.01)   return `$${usd.toFixed(4)}`;
  if (usd < 1)      return `$${usd.toFixed(3)}`;
  return `$${usd.toFixed(2)}`;
}

/** Format latency */
function formatLatency(ms) {
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

// ── Main Export ───────────────────────────────────────────────────────────────

/**
 * Estimate cost for a given prompt text and provider.
 *
 * @param {string} text — prompt text
 * @param {string|null} providerId — key in PROVIDERS, or null to auto-detect from hostname
 * @returns {CostEstimate}
 */
export function estimateCost(text, providerId = null) {
  // Auto-detect provider from current page
  if (!providerId) {
    const host = (typeof window !== "undefined" ? window.location.hostname : "") || "";
    for (const [domain, id] of Object.entries(SITE_DEFAULT_PROVIDER)) {
      if (host.includes(domain)) {
        providerId = id;
        break;
      }
    }
    if (!providerId) providerId = "gpt-4o"; // safe default
  }

  const current = PROVIDERS[providerId];
  if (!current) return null;

  const inputTokens = estimateInputTokens(text);
  const outputTokens = estimateOutputTokens(text, inputTokens);
  const totalTokens = inputTokens + outputTokens;

  const inputCost  = (inputTokens / 1_000_000) * current.inputPer1M;
  const outputCost = (outputTokens / 1_000_000) * current.outputPer1M;
  const totalCost  = inputCost + outputCost;

  // Find the cheapest alternative with quality ≥ 75% of current
  const qualityThreshold = Math.max(60, current.qualityScore * 0.75);
  const alternatives = Object.entries(PROVIDERS)
    .filter(([id, p]) => id !== providerId && p.qualityScore >= qualityThreshold)
    .map(([id, p]) => {
      const altInputCost  = (inputTokens / 1_000_000) * p.inputPer1M;
      const altOutputCost = (outputTokens / 1_000_000) * p.outputPer1M;
      const altTotal      = altInputCost + altOutputCost;
      const savings       = totalCost > 0 ? Math.round((1 - altTotal / totalCost) * 100) : 0;
      return {
        id,
        label: p.label,
        provider: p.provider,
        icon: p.icon,
        color: p.color,
        totalCost: altTotal,
        formattedCost: formatCost(altTotal),
        qualityPct: Math.round((p.qualityScore / current.qualityScore) * 100),
        savings,
        latency: formatLatency(p.avgLatencyMs),
        latencyMs: p.avgLatencyMs,
      };
    })
    .sort((a, b) => a.totalCost - b.totalCost)
    .slice(0, 3);

  // Best recommendation = cheapest with savings > 20%
  const recommended = alternatives.find(a => a.savings > 20) || null;

  return {
    current: {
      id: providerId,
      label: current.label,
      provider: current.provider,
      icon: current.icon,
      color: current.color,
      formattedCost: formatCost(totalCost),
      totalCost,
    },
    inputTokens,
    outputTokens,
    totalTokens,
    estimatedLatency: formatLatency(current.avgLatencyMs),
    estimatedLatencyMs: current.avgLatencyMs,
    alternatives,
    recommended,
    disclaimer: "Estimates based on public pricing as of July 2025. Actual costs may vary.",
  };
}

/**
 * Returns the provider for the current hostname
 */
export function getCurrentProvider() {
  const host = (typeof window !== "undefined" ? window.location.hostname : "") || "";
  for (const [domain, id] of Object.entries(SITE_DEFAULT_PROVIDER)) {
    if (host.includes(domain)) return { id, ...PROVIDERS[id] };
  }
  return null;
}
