/**
 * STEP 8 — High-Density Data Grid (HARDENED)
 * Powered by @tanstack/react-table.
 * React 18 render deferral: useTransition for filter, useDeferredValue for derived data.
 * Full data-testid instrumentation for E2E + visual regression.
 */
import { useState, useMemo, useTransition, useDeferredValue } from 'react';
import {
  useReactTable, getCoreRowModel, getSortedRowModel,
  getFilteredRowModel, getPaginationRowModel, flexRender,
} from '@tanstack/react-table';
import { ChevronUp, ChevronDown, ChevronsUpDown, Search, ChevronLeft, ChevronRight, Eye, Loader2 } from 'lucide-react';

// ── Sort icon helper ──────────────────────────────────────

const SortIcon = ({ column }) => {
  const sorted = column.getIsSorted();
  if (sorted === 'asc') return <ChevronUp className="h-3.5 w-3.5 text-indigo-500" />;
  if (sorted === 'desc') return <ChevronDown className="h-3.5 w-3.5 text-indigo-500" />;
  return <ChevronsUpDown className="h-3.5 w-3.5 opacity-30" />;
};

// ── Score sparkline (inline mini-bar) ────────────────────

export const ScoreBar = ({ value, max = 10, colorClass = '' }) => {
  const pct = Math.min(100, (value / max) * 100);
  const auto = pct >= 80 ? 'bg-emerald-500' : pct >= 60 ? 'bg-amber-500' : 'bg-red-500';
  return (
    <div className="flex items-center gap-2" data-testid="scorebar">
      <div className="flex-1 h-1.5 rounded-full bg-slate-200 dark:bg-slate-700 overflow-hidden">
        <div className={`h-full rounded-full transition-all ${colorClass || auto}`} style={{ width: `${pct}%` }} />
      </div>
      <span className="text-xs font-semibold tabular-nums w-8 text-right">{value}/{max}</span>
    </div>
  );
};

// ── Main DataGrid component ───────────────────────────────

export const DataGrid = ({
  data = [],
  columns = [],
  darkMode = false,
  searchPlaceholder = 'Filter...',
  pageSize = 10,
  showColumnToggle = true,
  className = '',
}) => {
  // ── React 18 Render Deferral ────────────────────────────
  // Input state: updated synchronously (keeps typing responsive)
  const [searchInput, setSearchInput] = useState('');
  // Deferred filter: React defers this update to keep UI responsive
  const deferredFilter = useDeferredValue(searchInput);
  // isPending: true when deferred update is still processing
  const isStale = searchInput !== deferredFilter;

  const [sorting, setSorting] = useState([]);
  const [columnVisibility, setColumnVisibility] = useState({});
  const [showColMenu, setShowColMenu] = useState(false);

  const table = useReactTable({
    data,
    columns,
    state: { globalFilter: deferredFilter, sorting, columnVisibility },
    onGlobalFilterChange: () => {}, // managed externally via deferredFilter
    onSortingChange: setSorting,
    onColumnVisibilityChange: setColumnVisibility,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
    initialState: { pagination: { pageSize } },
  });

  const rows = table.getRowModel().rows;

  const th = `px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider select-none border-b ${
    darkMode ? 'text-slate-400 border-slate-700 bg-slate-800' : 'text-slate-500 border-slate-200 bg-slate-50'
  }`;
  const td = `px-4 py-3 text-sm border-b ${
    darkMode ? 'text-slate-300 border-slate-700/50' : 'text-slate-700 border-slate-100'
  }`;
  const rowBase = `transition-colors ${darkMode ? 'hover:bg-slate-800/50' : 'hover:bg-slate-50'}`;

  return (
    <div
      data-testid="history-grid"
      className={`rounded-2xl border overflow-hidden ${darkMode ? 'border-slate-700 bg-slate-900' : 'border-slate-200 bg-white'} ${className}`}
    >
      {/* Toolbar */}
      <div className={`flex items-center gap-3 px-4 py-3 border-b ${darkMode ? 'border-slate-700' : 'border-slate-200'}`}>
        <div className="relative flex-1 max-w-xs">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-slate-400" />
          <input
            data-testid="grid-search"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder={searchPlaceholder}
            className={`w-full pl-9 pr-3 py-2 text-sm rounded-xl border outline-none focus:ring-2 focus:ring-indigo-500 transition-all ${
              darkMode
                ? 'bg-slate-800 border-slate-600 text-white placeholder:text-slate-500'
                : 'bg-white border-slate-200 text-slate-900 placeholder:text-slate-400'
            }`}
          />
          {/* Deferred update indicator */}
          {isStale && (
            <Loader2 className="absolute right-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-indigo-400 animate-spin" />
          )}
        </div>
        <span
          data-testid="grid-row-count"
          className={`text-xs ${darkMode ? 'text-slate-500' : 'text-slate-400'} ${isStale ? 'opacity-50' : ''}`}
        >
          {table.getFilteredRowModel().rows.length} rows
        </span>
        {showColumnToggle && (
          <div className="relative">
            <button
              data-testid="column-toggle"
              onClick={() => setShowColMenu((v) => !v)}
              className={`flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-medium transition-all ${
                darkMode ? 'bg-slate-800 text-slate-300 hover:bg-slate-700' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              <Eye className="h-3.5 w-3.5" /> Columns
            </button>
            {showColMenu && (
              <div
                data-testid="column-menu"
                className={`absolute right-0 top-full mt-2 z-50 w-44 rounded-xl border shadow-xl p-2 ${
                  darkMode ? 'bg-slate-800 border-slate-700' : 'bg-white border-slate-200'
                }`}
              >
                {table.getAllLeafColumns().map((col) => (
                  <label key={col.id} className={`flex items-center gap-2 px-2 py-1.5 rounded-lg cursor-pointer text-xs ${
                    darkMode ? 'text-slate-300 hover:bg-slate-700' : 'text-slate-700 hover:bg-slate-50'
                  }`}>
                    <input type="checkbox" checked={col.getIsVisible()} onChange={col.getToggleVisibilityHandler()} className="accent-indigo-600" />
                    {col.id}
                  </label>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Table */}
      <div className={`overflow-x-auto ${isStale ? 'opacity-80 transition-opacity' : ''}`}>
        <table className="w-full border-collapse">
          <thead>
            {table.getHeaderGroups().map((hg) => (
              <tr key={hg.id}>
                {hg.headers.map((header) => (
                  <th
                    key={header.id}
                    className={th}
                    style={{ width: header.getSize() !== 150 ? header.getSize() : undefined }}
                    onClick={header.column.getToggleSortingHandler()}
                  >
                    <div className={`flex items-center gap-1.5 ${header.column.getCanSort() ? 'cursor-pointer' : ''}`}>
                      {flexRender(header.column.columnDef.header, header.getContext())}
                      {header.column.getCanSort() && <SortIcon column={header.column} />}
                    </div>
                  </th>
                ))}
              </tr>
            ))}
          </thead>
          <tbody>
            {rows.length === 0 ? (
              <tr>
                <td colSpan={columns.length} className={`py-12 text-center text-sm ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>
                  No data available
                </td>
              </tr>
            ) : (
              rows.map((row, idx) => (
                <tr key={row.id} className={rowBase} data-testid={`history-row-${idx}`}>
                  {row.getVisibleCells().map((cell) => (
                    <td key={cell.id} className={td}>
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </td>
                  ))}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* Pagination */}
      {table.getPageCount() > 1 && (
        <div className={`flex items-center justify-between px-4 py-3 border-t ${darkMode ? 'border-slate-700' : 'border-slate-200'}`}>
          <span data-testid="grid-page-indicator" className={`text-xs ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>
            Page {table.getState().pagination.pageIndex + 1} of {table.getPageCount()}
          </span>
          <div className="flex items-center gap-1">
            <button
              data-testid="grid-prev-page"
              onClick={() => table.previousPage()}
              disabled={!table.getCanPreviousPage()}
              className={`p-1.5 rounded-lg transition-all disabled:opacity-30 ${darkMode ? 'hover:bg-slate-800' : 'hover:bg-slate-100'}`}
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <button
              data-testid="grid-next-page"
              onClick={() => table.nextPage()}
              disabled={!table.getCanNextPage()}
              className={`p-1.5 rounded-lg transition-all disabled:opacity-30 ${darkMode ? 'hover:bg-slate-800' : 'hover:bg-slate-100'}`}
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

export default DataGrid;
