/**
 * PromptPilot — Local Analytics Tracker
 * All data stays in chrome.storage.local. Never sent externally.
 */

const ANALYTICS_KEY = "pp_analytics";

const DEFAULT_STATE = {
  totalOptimizations: 0,
  acceptedSuggestions: 0,
  dismissedSuggestions: 0,
  totalSavingsUsd: 0,        // cumulative estimated savings vs GPT-4o
  totalTokensProcessed: 0,
  presetCounts: {},           // { auto: 12, pro: 5, ... }
  scoreHistory: [],           // last 100 scores [{ score, ts }]
  weeklyActivity: {},         // { "2025-07-15": 3, ... }
  sessionCount: 0,
  lastActiveDate: null,
};

async function read() {
  try {
    const result = await chrome.storage.local.get([ANALYTICS_KEY]);
    const stored = result?.[ANALYTICS_KEY];
    return stored && typeof stored === "object" ? { ...DEFAULT_STATE, ...stored } : { ...DEFAULT_STATE };
  } catch {
    return { ...DEFAULT_STATE };
  }
}

async function write(data) {
  try {
    await chrome.storage.local.set({ [ANALYTICS_KEY]: data });
  } catch {
    // ignore
  }
}

function todayKey() {
  return new Date().toISOString().slice(0, 10);
}

// ── Event Tracking ────────────────────────────────────────────────────────────

/**
 * Track an optimization run.
 * @param {{ preset: string, score: number|null, savingsUsd: number, tokens: number }} opts
 */
export async function trackOptimization({ preset = "auto", score = null, savingsUsd = 0, tokens = 0 } = {}) {
  const data = await read();
  data.totalOptimizations += 1;
  data.totalSavingsUsd = +(data.totalSavingsUsd + savingsUsd).toFixed(6);
  data.totalTokensProcessed += tokens;
  data.presetCounts[preset] = (data.presetCounts[preset] || 0) + 1;

  const today = todayKey();
  data.weeklyActivity[today] = (data.weeklyActivity[today] || 0) + 1;
  data.lastActiveDate = today;

  if (score !== null) {
    data.scoreHistory.push({ score, ts: Date.now() });
    if (data.scoreHistory.length > 100) data.scoreHistory = data.scoreHistory.slice(-100);
  }

  await write(data);
}

/**
 * Track when user accepts a suggestion.
 */
export async function trackAccepted() {
  const data = await read();
  data.acceptedSuggestions += 1;
  await write(data);
}

/**
 * Track when user dismisses a suggestion.
 */
export async function trackDismissed() {
  const data = await read();
  data.dismissedSuggestions += 1;
  await write(data);
}

/**
 * Increment session counter (call on content script init).
 */
export async function trackSession() {
  const data = await read();
  data.sessionCount += 1;
  data.lastActiveDate = todayKey();
  await write(data);
}

// ── Derived Stats ─────────────────────────────────────────────────────────────

/**
 * Compute derived analytics for the Stats panel.
 * @returns {AnalyticsStats}
 */
export async function getStats() {
  const data = await read();

  // Acceptance rate
  const totalDecisions = data.acceptedSuggestions + data.dismissedSuggestions;
  const acceptanceRate = totalDecisions > 0
    ? Math.round((data.acceptedSuggestions / totalDecisions) * 100)
    : 0;

  // Average score (last 50)
  const recentScores = data.scoreHistory.slice(-50);
  const avgScore = recentScores.length > 0
    ? Math.round(recentScores.reduce((s, e) => s + e.score, 0) / recentScores.length)
    : 0;

  // Top preset
  const presetEntries = Object.entries(data.presetCounts);
  const topPreset = presetEntries.sort((a, b) => b[1] - a[1])[0]?.[0] || "auto";
  const topPresetCount = data.presetCounts[topPreset] || 0;

  // 7-day sparkline
  const sparkline = [];
  for (let i = 6; i >= 0; i--) {
    const d = new Date();
    d.setDate(d.getDate() - i);
    const key = d.toISOString().slice(0, 10);
    sparkline.push({
      label: d.toLocaleDateString("en", { weekday: "short" }),
      date: key,
      count: data.weeklyActivity[key] || 0,
    });
  }

  // Score trend (last 7 entries)
  const scoreTrend = data.scoreHistory.slice(-7).map((e) => e.score);

  // Format savings
  const savingsFormatted = data.totalSavingsUsd < 0.01
    ? `$${(data.totalSavingsUsd * 100).toFixed(1)}¢`
    : `$${data.totalSavingsUsd.toFixed(2)}`;

  return {
    totalOptimizations: data.totalOptimizations,
    acceptedSuggestions: data.acceptedSuggestions,
    dismissedSuggestions: data.dismissedSuggestions,
    acceptanceRate,
    avgScore,
    scoreTrend,
    totalSavingsUsd: data.totalSavingsUsd,
    savingsFormatted,
    totalTokensProcessed: data.totalTokensProcessed,
    topPreset,
    topPresetCount,
    sessionCount: data.sessionCount,
    lastActiveDate: data.lastActiveDate,
    sparkline,
  };
}

/**
 * Reset all analytics data.
 */
export async function resetAnalytics() {
  await write({ ...DEFAULT_STATE });
}
