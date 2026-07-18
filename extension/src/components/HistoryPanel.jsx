import { useState, useEffect, useCallback, useRef } from "react";
import { getHistory, toggleFavorite, deleteHistory, clearHistory, exportHistory, getHistoryStats } from "../content/history";

const PAGE_SIZE = 15;

function HistoryItem({ entry, onFavorite, onDelete, onUse }) {
  const [expanded, setExpanded] = useState(false);
  return (
    <div className="pp-history-item" data-favorite={entry.favorite}>
      <div className="pp-history-item-header" onClick={() => setExpanded(e => !e)}>
        <div className="pp-history-item-score" style={{ color: entry.score >= 70 ? "#10b981" : entry.score >= 50 ? "#6366f1" : "#f59e0b" }}>
          {entry.score != null ? entry.score : "–"}
        </div>
        <div className="pp-history-item-body">
          <div className="pp-history-item-prompt">{entry.prompt.slice(0, 80)}{entry.prompt.length > 80 ? "…" : ""}</div>
          <div className="pp-history-item-meta">
            <span>{entry.date}</span>
            {entry.preset !== "auto" && <span className="pp-chip">{entry.preset}</span>}
            {entry.site && <span className="pp-chip pp-chip--site">{entry.site.replace("www.", "")}</span>}
          </div>
        </div>
        <div className="pp-history-item-actions">
          <button
            className={`pp-icon-btn ${entry.favorite ? "pp-icon-btn--active" : ""}`}
            title={entry.favorite ? "Unfavorite" : "Favorite"}
            onClick={(e) => { e.stopPropagation(); onFavorite(entry.id); }}
            aria-label={entry.favorite ? "Remove from favorites" : "Add to favorites"}
          >
            {entry.favorite ? "★" : "☆"}
          </button>
          <button className="pp-icon-btn pp-icon-btn--use" title="Use this prompt" onClick={(e) => { e.stopPropagation(); onUse(entry); }} aria-label="Copy prompt to clipboard">
            ↑
          </button>
          <button className="pp-icon-btn pp-icon-btn--delete" title="Delete" onClick={(e) => { e.stopPropagation(); onDelete(entry.id); }} aria-label="Delete history entry">
            ×
          </button>
        </div>
      </div>
      {expanded && entry.optimizedPrompt && (
        <div className="pp-history-item-expanded">
          <div className="pp-history-item-expanded-label">Optimized version</div>
          <div className="pp-history-item-expanded-text">{entry.optimizedPrompt}</div>
        </div>
      )}
    </div>
  );
}

export default function HistoryPanel() {
  const [entries, setEntries] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [query, setQuery] = useState("");
  const [onlyFavorites, setOnlyFavorites] = useState(false);
  const [loading, setLoading] = useState(true);
  const [copiedId, setCopiedId] = useState(null);
  const [stats, setStats] = useState(null);
  const debounceRef = useRef(null);

  const load = useCallback(async (pg = 0, q = query, favs = onlyFavorites) => {
    setLoading(true);
    try {
      const result = await getHistory({ page: pg, pageSize: PAGE_SIZE, query: q, onlyFavorites: favs });
      if (pg === 0) setEntries(result.entries);
      else setEntries(prev => [...prev, ...result.entries]);
      setTotal(result.total);
      setHasMore(result.hasMore);
      setPage(pg);
    } finally {
      setLoading(false);
    }
  }, [query, onlyFavorites]);

  useEffect(() => { load(0); getHistoryStats().then(setStats); }, []);

  const onSearchChange = (e) => {
    const q = e.target.value;
    setQuery(q);
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => load(0, q, onlyFavorites), 300);
  };

  const onFavoriteToggle = async (id) => {
    await toggleFavorite(id);
    load(0);
  };

  const onDelete = async (id) => {
    await deleteHistory(id);
    load(0);
  };

  const onUse = async (entry) => {
    try {
      await navigator.clipboard.writeText(entry.optimizedPrompt || entry.prompt);
      setCopiedId(entry.id);
      setTimeout(() => setCopiedId(null), 1500);
    } catch { /* ignore */ }
  };

  const onClearAll = async () => {
    if (!window.confirm("Clear all history? This cannot be undone.")) return;
    await clearHistory();
    setEntries([]); setTotal(0); setHasMore(false); setStats(null);
  };

  const onExport = async () => {
    const json = await exportHistory();
    const blob = new Blob([json], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = `promptpilot-history-${Date.now()}.json`; a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="pp-panel" role="tabpanel" aria-label="Prompt history">
      {/* Stats bar */}
      {stats && (
        <div className="pp-stats-bar">
          <span className="pp-stat"><strong>{stats.total}</strong> prompts</span>
          <span className="pp-stat-dot" aria-hidden="true">·</span>
          <span className="pp-stat"><strong>{stats.avgScore}</strong> avg score</span>
          <span className="pp-stat-dot" aria-hidden="true">·</span>
          <span className="pp-stat"><strong>★ {stats.favorites}</strong> saved</span>
        </div>
      )}

      {/* Toolbar */}
      <div className="pp-panel-toolbar">
        <div className="pp-search-wrap">
          <span className="pp-search-icon" aria-hidden="true">🔍</span>
          <input
            type="search"
            className="pp-search"
            placeholder="Search history…"
            value={query}
            onChange={onSearchChange}
            aria-label="Search history"
            id="pp-history-search"
          />
        </div>
        <button
          className={`pp-filter-btn ${onlyFavorites ? "pp-filter-btn--active" : ""}`}
          onClick={() => { const f = !onlyFavorites; setOnlyFavorites(f); load(0, query, f); }}
          aria-pressed={onlyFavorites}
          title="Show only favorites"
        >
          ★
        </button>
        <button className="pp-icon-btn pp-icon-btn--sm" title="Export history as JSON" onClick={onExport} aria-label="Export history">⬇</button>
        <button className="pp-icon-btn pp-icon-btn--sm pp-icon-btn--danger" title="Clear all history" onClick={onClearAll} aria-label="Clear all history">🗑</button>
      </div>

      {/* List */}
      {loading && entries.length === 0 ? (
        <div className="pp-empty pp-thinking">Loading</div>
      ) : entries.length === 0 ? (
        <div className="pp-empty">
          <div className="pp-empty-icon">📭</div>
          <div>{query ? "No matches found" : onlyFavorites ? "No favorites yet" : "No history yet"}</div>
          <div className="pp-empty-hint">Prompts you optimize will appear here</div>
        </div>
      ) : (
        <div className="pp-history-list">
          {entries.map((entry) => (
            <HistoryItem
              key={entry.id}
              entry={entry}
              onFavorite={onFavoriteToggle}
              onDelete={onDelete}
              onUse={onUse}
            />
          ))}
          {copiedId && <div className="pp-toast">✓ Copied to clipboard</div>}
          {hasMore && (
            <button className="pp-load-more" onClick={() => load(page + 1)}>
              Load more ({total - entries.length} remaining)
            </button>
          )}
        </div>
      )}
    </div>
  );
}
