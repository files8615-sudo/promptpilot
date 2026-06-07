/* Governance Dashboard — shared design tokens & utilities */
import { useState } from 'react';

// ── Stat Card ──────────────────────────────────────────────────
export function StatCard({ label, value, sub, color = 'indigo', icon, trend }) {
  const colors = {
    indigo: 'from-indigo-500 to-indigo-600',
    emerald: 'from-emerald-500 to-emerald-600',
    amber: 'from-amber-500 to-amber-600',
    rose: 'from-rose-500 to-rose-600',
    violet: 'from-violet-500 to-violet-600',
    cyan: 'from-cyan-500 to-cyan-600',
    slate: 'from-slate-500 to-slate-600',
  };
  return (
    <div className="bg-white/5 border border-white/10 rounded-2xl p-5 backdrop-blur-sm hover:border-white/20 transition-all duration-300 group">
      <div className="flex items-start justify-between mb-3">
        <span className="text-xs font-medium text-slate-400 uppercase tracking-wider">{label}</span>
        {icon && (
          <div className={`w-8 h-8 rounded-lg bg-gradient-to-br ${colors[color]} flex items-center justify-center text-white text-sm`}>
            {icon}
          </div>
        )}
      </div>
      <div className="text-3xl font-bold text-white mb-1">{value ?? '—'}</div>
      {sub && <div className="text-xs text-slate-400">{sub}</div>}
      {trend !== undefined && (
        <div className={`text-xs mt-2 font-medium ${trend >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
          {trend >= 0 ? '↑' : '↓'} {Math.abs(trend).toFixed(1)}%
        </div>
      )}
    </div>
  );
}

// ── Section header ─────────────────────────────────────────────
export function SectionHeader({ title, sub, badge }) {
  return (
    <div className="flex items-center gap-3 mb-6">
      <div>
        <h2 className="text-xl font-bold text-white">{title}</h2>
        {sub && <p className="text-sm text-slate-400 mt-0.5">{sub}</p>}
      </div>
      {badge && (
        <span className="ml-auto text-xs px-2.5 py-1 rounded-full bg-indigo-500/20 text-indigo-300 border border-indigo-500/30 font-medium">
          {badge}
        </span>
      )}
    </div>
  );
}

// ── Badge ──────────────────────────────────────────────────────
export function Badge({ children, variant = 'default' }) {
  const variants = {
    default: 'bg-slate-700 text-slate-300',
    success: 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30',
    warning: 'bg-amber-500/20 text-amber-300 border border-amber-500/30',
    danger: 'bg-rose-500/20 text-rose-300 border border-rose-500/30',
    info: 'bg-indigo-500/20 text-indigo-300 border border-indigo-500/30',
    violet: 'bg-violet-500/20 text-violet-300 border border-violet-500/30',
  };
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium ${variants[variant]}`}>
      {children}
    </span>
  );
}

// ── Table ──────────────────────────────────────────────────────
export function DataTable({ columns, rows, onRowClick, emptyMsg = 'No data' }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-white/10">
            {columns.map(col => (
              <th key={col.key} className="text-left text-xs text-slate-400 uppercase tracking-wider pb-3 pr-4 font-medium">
                {col.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr><td colSpan={columns.length} className="text-center text-slate-500 py-8">{emptyMsg}</td></tr>
          ) : rows.map((row, i) => (
            <tr
              key={i}
              onClick={() => onRowClick?.(row)}
              className={`border-b border-white/5 hover:bg-white/5 transition-colors ${onRowClick ? 'cursor-pointer' : ''}`}
            >
              {columns.map(col => (
                <td key={col.key} className="py-3 pr-4 text-slate-300">
                  {col.render ? col.render(row[col.key], row) : row[col.key] ?? '—'}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ── Progress bar ───────────────────────────────────────────────
export function ProgressBar({ value, max = 1, color = 'indigo', label, showPct = true }) {
  const pct = Math.min(100, Math.round((value / max) * 100));
  const colors = {
    indigo: 'bg-indigo-500',
    emerald: 'bg-emerald-500',
    amber: 'bg-amber-500',
    rose: 'bg-rose-500',
  };
  return (
    <div>
      {(label || showPct) && (
        <div className="flex justify-between text-xs text-slate-400 mb-1">
          <span>{label}</span>
          {showPct && <span>{pct}%</span>}
        </div>
      )}
      <div className="h-2 bg-white/10 rounded-full overflow-hidden">
        <div
          className={`h-full ${colors[color] || colors.indigo} rounded-full transition-all duration-500`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

// ── Panel wrapper ──────────────────────────────────────────────
export function Panel({ children, className = '' }) {
  return (
    <div className={`bg-white/5 border border-white/10 rounded-2xl p-6 backdrop-blur-sm ${className}`}>
      {children}
    </div>
  );
}

// ── Loading skeleton ───────────────────────────────────────────
export function Skeleton({ className = 'h-4 w-full' }) {
  return <div className={`animate-pulse bg-white/10 rounded-lg ${className}`} />;
}

// ── Status dot ────────────────────────────────────────────────
export function StatusDot({ status }) {
  const colors = {
    healthy: 'bg-emerald-400 shadow-[0_0_6px_rgba(52,211,153,0.8)]',
    degraded: 'bg-amber-400 shadow-[0_0_6px_rgba(251,191,36,0.8)]',
    down: 'bg-rose-400 shadow-[0_0_6px_rgba(248,113,113,0.8)]',
    unknown: 'bg-slate-400',
  };
  return <span className={`inline-block w-2 h-2 rounded-full ${colors[status] || colors.unknown}`} />;
}

// ── Mini Sparkline (no recharts dep needed for simple use) ─────
export function MiniBar({ values = [], color = '#6366f1', height = 32 }) {
  if (!values.length) return null;
  const max = Math.max(...values, 1);
  return (
    <div className="flex items-end gap-0.5" style={{ height }}>
      {values.map((v, i) => (
        <div
          key={i}
          className="flex-1 rounded-sm transition-all duration-300"
          style={{ height: `${Math.max(4, (v / max) * height)}px`, background: color, opacity: 0.7 + (i / values.length) * 0.3 }}
        />
      ))}
    </div>
  );
}

// ── JSON viewer ────────────────────────────────────────────────
export function JsonViewer({ data, maxHeight = 300 }) {
  const [expanded, setExpanded] = useState(false);
  const str = JSON.stringify(data, null, 2);
  return (
    <div className="relative">
      <pre
        className="text-xs text-slate-300 bg-slate-900/60 rounded-xl p-4 overflow-auto font-mono leading-relaxed"
        style={{ maxHeight: expanded ? 'none' : maxHeight }}
      >
        {str}
      </pre>
      {str.length > 500 && (
        <button
          onClick={() => setExpanded(!expanded)}
          className="mt-2 text-xs text-indigo-400 hover:text-indigo-300"
        >
          {expanded ? 'Collapse' : 'Expand all'}
        </button>
      )}
    </div>
  );
}

// ── Formatters ─────────────────────────────────────────────────
export const fmt = {
  pct: (v) => v != null ? `${(v * 100).toFixed(1)}%` : '—',
  usd: (v) => v != null ? `$${Number(v).toFixed(4)}` : '—',
  ts: (v) => v ? new Date(v * 1000).toLocaleString() : '—',
  num: (v) => v != null ? Number(v).toLocaleString() : '—',
  round2: (v) => v != null ? Number(v).toFixed(2) : '—',
  round3: (v) => v != null ? Number(v).toFixed(3) : '—',
};
