/**
 * PromptPilot — Prompt History
 * Backed by chrome.storage.local. Max 500 entries (LRU eviction).
 * All operations are async and safe to call from content scripts.
 */

const STORAGE_KEY = "pp_prompt_history";
const MAX_ENTRIES = 500;

/**
 * @typedef {Object} HistoryEntry
 * @property {string} id
 * @property {string} prompt
 * @property {string} optimizedPrompt
 * @property {number} timestamp
 * @property {string} date — human-readable
 * @property {number|null} score
 * @property {string|null} provider
 * @property {number} estimatedSavings — in USD cents
 * @property {boolean} favorite
 * @property {string} preset — rewrite preset used
 * @property {string} site — hostname
 */

function generateId() {
  return `pp_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
}

function formatDate(ts) {
  const d = new Date(ts);
  const now = new Date();
  const diffMs = now - d;
  const diffMins = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMs / 3600000);
  const diffDays = Math.floor(diffMs / 86400000);

  if (diffMins < 1)    return "Just now";
  if (diffMins < 60)   return `${diffMins}m ago`;
  if (diffHours < 24)  return `${diffHours}h ago`;
  if (diffDays < 7)    return `${diffDays}d ago`;
  return d.toLocaleDateString();
}

async function readAll() {
  try {
    const result = await chrome.storage.local.get([STORAGE_KEY]);
    const entries = result?.[STORAGE_KEY];
    return Array.isArray(entries) ? entries : [];
  } catch {
    return [];
  }
}

async function writeAll(entries) {
  try {
    await chrome.storage.local.set({ [STORAGE_KEY]: entries });
  } catch {
    // ignore write errors silently
  }
}

// ── Public API ────────────────────────────────────────────────────────────────

/**
 * Save a new history entry. Auto-evicts oldest entries if > MAX_ENTRIES.
 */
export async function saveHistory(entry) {
  const entries = await readAll();
  const newEntry = {
    id: generateId(),
    prompt: (entry.prompt || "").slice(0, 2000),
    optimizedPrompt: (entry.optimizedPrompt || "").slice(0, 2000),
    timestamp: Date.now(),
    date: formatDate(Date.now()),
    score: entry.score ?? null,
    provider: entry.provider || null,
    estimatedSavings: entry.estimatedSavings || 0,
    favorite: false,
    preset: entry.preset || "auto",
    site: entry.site || (typeof window !== "undefined" ? window.location.hostname : ""),
  };

  // Prepend to start (newest first)
  entries.unshift(newEntry);

  // LRU eviction — keep non-favorites; drop oldest
  if (entries.length > MAX_ENTRIES) {
    const favorites = entries.filter((e) => e.favorite);
    const nonFavorites = entries.filter((e) => !e.favorite);
    const trimmed = nonFavorites.slice(0, MAX_ENTRIES - favorites.length);
    await writeAll([...favorites, ...trimmed]);
  } else {
    await writeAll(entries);
  }

  return newEntry;
}

/**
 * Get paginated history, with optional search query.
 * @param {{ page: number, pageSize: number, query: string, onlyFavorites: boolean }} options
 */
export async function getHistory({ page = 0, pageSize = 20, query = "", onlyFavorites = false } = {}) {
  const entries = await readAll();

  let filtered = entries;
  if (onlyFavorites) filtered = filtered.filter((e) => e.favorite);
  if (query.trim()) {
    const q = query.trim().toLowerCase();
    filtered = filtered.filter(
      (e) =>
        e.prompt.toLowerCase().includes(q) ||
        e.preset.toLowerCase().includes(q) ||
        (e.provider || "").toLowerCase().includes(q)
    );
  }

  const total = filtered.length;
  const slice = filtered.slice(page * pageSize, (page + 1) * pageSize);
  return { entries: slice, total, hasMore: (page + 1) * pageSize < total };
}

/**
 * Toggle favorite status on an entry.
 */
export async function toggleFavorite(id) {
  const entries = await readAll();
  const idx = entries.findIndex((e) => e.id === id);
  if (idx === -1) return null;
  entries[idx] = { ...entries[idx], favorite: !entries[idx].favorite };
  await writeAll(entries);
  return entries[idx];
}

/**
 * Delete a single history entry by id.
 */
export async function deleteHistory(id) {
  const entries = await readAll();
  await writeAll(entries.filter((e) => e.id !== id));
}

/**
 * Clear all history.
 */
export async function clearHistory() {
  await writeAll([]);
}

/**
 * Export all history as a JSON string (for download).
 */
export async function exportHistory() {
  const entries = await readAll();
  return JSON.stringify(
    {
      exportedAt: new Date().toISOString(),
      version: "1.0",
      count: entries.length,
      entries,
    },
    null,
    2
  );
}

/**
 * Import history from a JSON string.
 * Merges with existing, de-duped by id.
 */
export async function importHistory(jsonString) {
  let data;
  try {
    data = JSON.parse(jsonString);
  } catch {
    throw new Error("Invalid JSON format");
  }

  const incoming = Array.isArray(data?.entries) ? data.entries : [];
  if (incoming.length === 0) return 0;

  const existing = await readAll();
  const existingIds = new Set(existing.map((e) => e.id));
  const newEntries = incoming.filter((e) => e.id && !existingIds.has(e.id));
  const merged = [...newEntries, ...existing].slice(0, MAX_ENTRIES);
  await writeAll(merged);
  return newEntries.length;
}

/**
 * Get quick stats for the analytics panel.
 */
export async function getHistoryStats() {
  const entries = await readAll();
  const total = entries.length;
  const withScore = entries.filter((e) => e.score !== null);
  const avgScore = withScore.length > 0
    ? Math.round(withScore.reduce((s, e) => s + e.score, 0) / withScore.length)
    : 0;
  const totalSavings = entries.reduce((s, e) => s + (e.estimatedSavings || 0), 0);
  const favorites = entries.filter((e) => e.favorite).length;

  // Most used preset
  const presetCounts = {};
  entries.forEach((e) => {
    presetCounts[e.preset] = (presetCounts[e.preset] || 0) + 1;
  });
  const topPreset = Object.entries(presetCounts).sort((a, b) => b[1] - a[1])[0]?.[0] || "auto";

  // 7-day sparkline data
  const days = [];
  for (let i = 6; i >= 0; i--) {
    const d = new Date();
    d.setDate(d.getDate() - i);
    d.setHours(0, 0, 0, 0);
    const nextD = new Date(d);
    nextD.setDate(nextD.getDate() + 1);
    const count = entries.filter((e) => e.timestamp >= d.getTime() && e.timestamp < nextD.getTime()).length;
    days.push({ label: d.toLocaleDateString("en", { weekday: "short" }), count });
  }

  return { total, avgScore, totalSavings, favorites, topPreset, sparkline: days };
}
