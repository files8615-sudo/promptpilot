/**
 * P1 — HistoryDataGrid
 * Replaces the manual grid in HistoryView with @tanstack/react-table.
 * Features: sort, filter, column toggle, sparkbars, top-savings panel.
 */
import { useMemo, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { createColumnHelper } from '@tanstack/react-table';
import { DataGrid, ScoreBar } from './ui/DataGrid';
import { TrendingUp, Trophy, LogIn } from 'lucide-react';

// ── Helpers ─────────────────────────────────────────────────────────────────

const fmt = {
  date: (s) => {
    try { return new Date(s).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: '2-digit' }); }
    catch { return s || '—'; }
  },
  token: (n) => n != null ? Number(n).toLocaleString() : '—',
  cost:  (n) => n != null ? `$${Number(n).toFixed(4)}` : '—',
  pct:   (n) => n != null ? `${Number(n).toFixed(1)}%` : '—',
  delta: (n) => {
    if (n == null) return <span className="text-slate-400">—</span>;
    const v = Number(n);
    if (v > 0) return <span className="font-semibold text-emerald-600">↓ {v.toFixed(1)}%</span>;
    if (v < 0) return <span className="font-semibold text-red-500">↑ {Math.abs(v).toFixed(1)}%</span>;
    return <span className="text-slate-500">0%</span>;
  },
};

// ── Enrich history items with computed metrics ───────────────────────────────

const enrich = (item) => {
  const raw      = item?.cost_estimate?.estimated_input_tokens  || item?.roi_audit?.baseline?.token_count  || 0;
  const opt      = item?.compression_report?.compressed_tokens  || item?.roi_audit?.optimized?.token_count || 0;
  const reduction = item?.compression_report?.reduction_pct
    || item?.roi_audit?.delta?.token_reduction_pct
    || (raw && opt ? ((raw - opt) / raw) * 100 : null);
  const costSaved = item?.roi_metrics?.cost_saved_usd       // authoritative backend value
    || item?.roi_audit?.delta?.cost_saved_usd              // AEE path fallback
    || null;                                               // never convert INR client-side
  const retries = item?.predictability_report?.estimated_retries_avoided
    || item?.roi_metrics?.retries_avoided || 0;
  const score   = item?.analysis
    ? (item.scoring_engine?.total_score || item.ai_evaluation?.score || null)
    : null;

  return { ...item, _enriched: { raw, opt, reduction, costSaved, retries, score } };
};

// ── Column helper ────────────────────────────────────────────────────────────

const col = createColumnHelper();

// ── Top Savings Section ──────────────────────────────────────────────────────

const TopSavings = ({ items, darkMode, onSelect }) => {
  const top = useMemo(() =>
    [...items]
      .filter((i) => i._enriched.reduction > 0)
      .sort((a, b) => b._enriched.reduction - a._enriched.reduction)
      .slice(0, 3),
    [items]
  );

  if (!top.length) return null;

  return (
    <div data-testid="top-savings" className={`rounded-2xl border p-4 mb-4 ${
      darkMode ? 'border-slate-700 bg-slate-900' : 'border-slate-200 bg-white'
    }`}>
      <div className="flex items-center gap-2 mb-3">
        <Trophy className="h-4 w-4 text-amber-500" />
        <span className={`text-sm font-semibold ${darkMode ? 'text-white' : 'text-slate-900'}`}>
          Top Savings Prompts
        </span>
        <span className={`text-xs ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>highest ROI</span>
      </div>
      <div className="space-y-2">
        {top.map((item, i) => (
          <button
            key={item.id}
            onClick={() => onSelect?.(item)}
            className={`w-full flex items-center gap-3 rounded-xl px-3 py-2.5 text-left transition-all ${
              darkMode ? 'hover:bg-slate-800 text-slate-200' : 'hover:bg-slate-50 text-slate-700'
            }`}
          >
            <span className={`w-6 h-6 rounded-full flex items-center justify-center text-xs font-bold flex-shrink-0 ${
              i === 0 ? 'bg-amber-100 text-amber-700' : darkMode ? 'bg-slate-700 text-slate-400' : 'bg-slate-100 text-slate-500'
            }`}>
              {i + 1}
            </span>
            <span className="flex-1 text-sm truncate">
              {item.raw_prompt?.slice(0, 60) || 'Untitled prompt'}...
            </span>
            <span className="flex-shrink-0">
              <ScoreBar
                value={Math.round(item._enriched.reduction)}
                max={100}
                colorClass="bg-emerald-500"
              />
            </span>
          </button>
        ))}
      </div>
    </div>
  );
};

// ── Main Component ───────────────────────────────────────────────────────────

const HistoryDataGrid = ({ historyItems = [], darkMode, isAuthenticated, onRequireLogin, onViewHistoryItem }) => {
  const navigate = useNavigate();

  const enriched = useMemo(() => historyItems.map(enrich), [historyItems]);

  const columns = useMemo(() => [
    col.accessor('raw_prompt', {
      header: 'Prompt',
      size: 260,
      cell: (info) => (
        <span className="block truncate max-w-[240px] text-sm" title={info.getValue()}>
          {info.getValue()?.slice(0, 60) || '—'}
        </span>
      ),
    }),
    col.accessor('_enriched.raw', {
      id: 'tokens_before',
      header: 'Tokens (before)',
      cell: (info) => <span className="tabular-nums text-sm">{fmt.token(info.getValue())}</span>,
    }),
    col.accessor('_enriched.opt', {
      id: 'tokens_after',
      header: 'Tokens (after)',
      cell: (info) => <span className="tabular-nums text-sm">{fmt.token(info.getValue())}</span>,
    }),
    col.accessor('_enriched.reduction', {
      id: 'savings_pct',
      header: 'Savings %',
      size: 160,
      cell: (info) => {
        const v = info.getValue();
        if (v == null) return <span className="text-slate-400 text-sm">—</span>;
        return (
          <div className="w-32">
            <ScoreBar value={Math.round(Math.max(0, v))} max={100} />
          </div>
        );
      },
    }),
    col.accessor('_enriched.costSaved', {
      id: 'cost_saved',
      header: 'Cost Saved',
      cell: (info) => {
        const v = info.getValue();
        if (!v) return <span className="text-slate-400 text-sm">—</span>;
        return <span className="text-sm font-semibold text-emerald-600">${Number(v).toFixed(5)}</span>;
      },
    }),
    col.accessor('_enriched.retries', {
      id: 'retries_avoided',
      header: 'Retries Avoided',
      cell: (info) => {
        const v = info.getValue();
        return <span className={`text-sm ${v > 0 ? 'text-violet-600 font-medium' : 'text-slate-400'}`}>{v || '—'}</span>;
      },
    }),
    col.accessor('_enriched.score', {
      id: 'score',
      header: 'Score',
      size: 100,
      cell: (info) => {
        const v = info.getValue();
        if (v == null) return <span className="text-slate-400 text-sm">—</span>;
        return (
          <span className={`text-sm font-bold ${v >= 8 ? 'text-emerald-600' : v >= 6 ? 'text-amber-600' : 'text-red-500'}`}>
            {v}/10
          </span>
        );
      },
    }),
    col.accessor('created_at', {
      header: 'Date',
      size: 100,
      cell: (info) => <span className="text-xs text-slate-400">{fmt.date(info.getValue())}</span>,
    }),
  ], []);

  const handleRowClick = useCallback((item) => {
    if (onViewHistoryItem) {
      onViewHistoryItem(item);
      navigate('/results');
    }
  }, [onViewHistoryItem, navigate]);

  return (
    <div className="space-y-4">
      {/* Auth banner */}
      {!isAuthenticated && (
        <div className={`rounded-2xl border p-4 flex items-center justify-between gap-4 ${
          darkMode ? 'border-indigo-800 bg-indigo-950/30' : 'border-indigo-200 bg-indigo-50'
        }`}>
          <div>
            <p className={`font-semibold text-sm ${darkMode ? 'text-indigo-300' : 'text-indigo-900'}`}>
              Cloud Sync Disabled
            </p>
            <p className={`text-xs mt-0.5 ${darkMode ? 'text-indigo-400' : 'text-indigo-700'}`}>
              History is device-only. Sign in to sync across sessions.
            </p>
          </div>
          <button
            onClick={onRequireLogin}
            className="shrink-0 inline-flex items-center gap-1.5 px-4 py-2 font-semibold text-sm rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white transition-all"
          >
            <LogIn className="h-3.5 w-3.5" />
            Sign In to Sync
          </button>
        </div>
      )}

      {/* Top savings */}
      <TopSavings items={enriched} darkMode={darkMode} onSelect={handleRowClick} />

      {/* Data grid */}
      {enriched.length === 0 ? (
        <div data-testid="history-empty" className={`rounded-2xl border p-10 text-center ${
          darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'
        }`}>
          <TrendingUp className={`h-10 w-10 mx-auto mb-3 ${darkMode ? 'text-slate-600' : 'text-slate-300'}`} />
          <h3 className={`text-lg font-semibold mb-1 ${darkMode ? 'text-white' : 'text-slate-900'}`}>
            No history yet
          </h3>
          <p className={`text-sm ${darkMode ? 'text-slate-400' : 'text-slate-500'}`}>
            Run a prompt analysis to start building your history.
          </p>
        </div>
      ) : (
        <DataGrid
          data={enriched}
          columns={columns}
          darkMode={darkMode}
          searchPlaceholder="Filter by prompt text..."
          pageSize={10}
          showColumnToggle
          className="animate-fade-in"
        />
      )}

      {/* Note */}
      <p className={`text-xs text-center ${darkMode ? 'text-slate-600' : 'text-slate-400'}`}>
        Click any row to open it in the Results view with full diff.
      </p>
    </div>
  );
};

export default HistoryDataGrid;
