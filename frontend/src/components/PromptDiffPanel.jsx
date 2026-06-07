/**
 * PromptDiffPanel — P0 Enhancement for ResultsView (HARDENED)
 * Tabbed: Diff | Optimized | Raw
 * Inline ROI indicators + collapsible "Explain Changes" panel
 * Lazy-loads DiffViewer. Full data-testid instrumentation.
 * React 18: useTransition for tab switching under heavy diff payloads.
 */
import { useState, useTransition, lazy, Suspense, useMemo } from 'react';
import {
  GitCompare, FileText, Code2, Copy, Check,
  ChevronDown, TrendingDown, DollarSign, RefreshCcw, Lightbulb, Loader2
} from 'lucide-react';

const DiffViewer = lazy(() => import('./ui/DiffViewer'));

// ── ROI Indicators ──────────────────────────────────────────────────────────

const ROIIndicators = ({ result, darkMode }) => {
  const compressionReport = result?.compression_report;
  const roiDelta = result?.roi_audit?.delta || {};

  const tokenReduction = compressionReport?.reduction_pct
    ? Math.round(compressionReport.reduction_pct)
    : null;

  // Backend-authoritative cost: roi_metrics is the single source of truth
  const costSaved = result?.roi_metrics?.cost_saved_usd
    ? Number(result.roi_metrics.cost_saved_usd).toFixed(4)
    : roiDelta?.cost_saved_usd
      ? Number(roiDelta.cost_saved_usd).toFixed(4)
      : null;

  const retriesAvoided = result?.predictability_report?.estimated_retries_avoided
    || result?.roi_metrics?.retries_avoided
    || null;

  if (!tokenReduction && !costSaved && !retriesAvoided) return null;

  const pill = `inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold ${
    darkMode ? 'bg-slate-800 border border-slate-700' : 'bg-white border border-slate-200 shadow-sm'
  }`;

  return (
    <div className="flex flex-wrap gap-2 mb-4" data-testid="roi-indicators">
      {tokenReduction !== null && (
        <span className={pill} data-testid="roi-pill-tokens">
          <TrendingDown className="h-3.5 w-3.5 text-emerald-500" />
          <span className={darkMode ? 'text-emerald-400' : 'text-emerald-700'}>
            ↓ {tokenReduction}% tokens
          </span>
        </span>
      )}
      {costSaved !== null && (
        <span className={pill} data-testid="roi-pill-cost">
          <DollarSign className="h-3.5 w-3.5 text-blue-500" />
          <span className={darkMode ? 'text-blue-400' : 'text-blue-700'}>
            ${costSaved} saved / run
          </span>
        </span>
      )}
      {retriesAvoided !== null && (
        <span className={pill} data-testid="roi-pill-retries">
          <RefreshCcw className="h-3.5 w-3.5 text-violet-500" />
          <span className={darkMode ? 'text-violet-400' : 'text-violet-700'}>
            ~{retriesAvoided} retries avoided
          </span>
        </span>
      )}
    </div>
  );
};

// ── Explain Changes Panel ───────────────────────────────────────────────────

const CHANGE_RULES = [
  {
    test: (r) => r?.compression_report?.reduction_pct > 5,
    label: (r) => `Removed filler words → saved ~${Math.round(r.compression_report.reduction_pct)}% tokens`,
  },
  {
    test: (r) => r?.analysis?.missing_fields?.length === 0,
    label: () => 'All required context fields populated → reduced ambiguity',
  },
  {
    test: (r) => r?.predictability_report?.structure_reliability === 'high',
    label: () => 'Structured output format enforced → fewer retries expected',
  },
  {
    test: (r) => r?.analysis?.tone && r.analysis.tone !== 'auto',
    label: (r) => `Tone calibrated to "${r.analysis.tone.replace('_', ' ')}" → better audience fit`,
  },
  {
    test: (r) => r?.optimization_data?.enabled,
    label: () => 'Optimization pass applied → prompt clarity score improved',
  },
  {
    test: (r) => r?.auto_fix_report?.enabled && r.auto_fix_report.attempts > 0,
    label: (r) => `Auto-fix applied ${r.auto_fix_report.attempts} correction(s) → final compliance ${r.auto_fix_report.final_compliance_score || 0}%`,
  },
  {
    test: (r) => r?.debugger_report?.ambiguity_score < 0.3,
    label: () => 'Ambiguity score below 30% → instructions are precise',
  },
];

const ExplainChangesPanel = ({ result, darkMode }) => {
  const [open, setOpen] = useState(false);

  const explanations = useMemo(() => {
    if (!result) return [];
    return CHANGE_RULES
      .filter((rule) => {
        try { return rule.test(result); }
        catch { return false; }
      })
      .map((rule) => {
        try { return rule.label(result); }
        catch { return null; }
      })
      .filter(Boolean);
  }, [result]);

  if (explanations.length === 0) return null;

  return (
    <div className={`rounded-2xl border overflow-hidden mb-4 ${
      darkMode ? 'border-slate-700' : 'border-slate-200'
    }`}>
      <button
        data-testid="explain-changes-toggle"
        onClick={() => setOpen((v) => !v)}
        className={`w-full flex items-center justify-between gap-3 px-4 py-3 text-sm font-semibold transition-colors ${
          darkMode
            ? 'bg-slate-800 text-slate-200 hover:bg-slate-700'
            : 'bg-slate-50 text-slate-700 hover:bg-slate-100'
        }`}
      >
        <span className="flex items-center gap-2">
          <Lightbulb className={`h-4 w-4 ${darkMode ? 'text-amber-400' : 'text-amber-500'}`} />
          Explain Changes
          <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
            darkMode ? 'bg-slate-700 text-slate-400' : 'bg-slate-200 text-slate-600'
          }`}>
            {explanations.length}
          </span>
        </span>
        <ChevronDown className={`h-4 w-4 transition-transform duration-200 ${open ? 'rotate-180' : ''}`} />
      </button>

      {open && (
        <div data-testid="explain-changes-content" className={`px-4 py-3 space-y-2 ${darkMode ? 'bg-slate-900' : 'bg-white'}`}>
          {explanations.map((text, i) => (
            <div key={i} className="flex items-start gap-2.5" data-testid="explain-item">
              <span className={`mt-1 h-1.5 w-1.5 rounded-full flex-shrink-0 ${
                darkMode ? 'bg-indigo-400' : 'bg-indigo-500'
              }`} />
              <p className={`text-sm ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>{text}</p>
            </div>
          ))}
          <p className={`text-xs mt-3 pt-3 border-t ${
            darkMode ? 'border-slate-700 text-slate-500' : 'border-slate-100 text-slate-400'
          }`}>
            All explanations are deterministically derived from your analysis data — not generated.
          </p>
        </div>
      )}
    </div>
  );
};

// ── Copy Button ─────────────────────────────────────────────────────────────

const CopyButton = ({ text, darkMode, label = 'Copy', testId = 'copy-btn' }) => {
  const [copied, setCopied] = useState(false);
  const handle = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch { /* ignore */ }
  };
  return (
    <button
      data-testid={testId}
      onClick={handle}
      className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-semibold transition-all ${
        copied
          ? 'bg-emerald-600 text-white'
          : darkMode
            ? 'bg-slate-700 text-slate-200 hover:bg-slate-600'
            : 'bg-white border border-slate-200 text-slate-700 hover:bg-slate-50'
      }`}
    >
      {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
      {copied ? 'Copied!' : label}
    </button>
  );
};

// ── Tab definitions ─────────────────────────────────────────────────────────

const TABS = [
  { id: 'diff',      label: 'Diff',      icon: GitCompare },
  { id: 'optimized', label: 'Optimized', icon: Check },
  { id: 'raw',       label: 'Raw',       icon: Code2 },
];

// ── Main Component ──────────────────────────────────────────────────────────

const PromptDiffPanel = ({ result, darkMode }) => {
  const [activeTab, setActiveTab] = useState('diff');

  // React 18: useTransition for non-blocking tab switches
  // Tab switch can trigger heavy diff re-render; defer it.
  const [isTabPending, startTabTransition] = useTransition();

  if (!result) return null;

  const { raw_prompt = '', best_prompt = '' } = result;

  const handleTabSwitch = (tabId) => {
    startTabTransition(() => {
      setActiveTab(tabId);
    });
  };

  const tabBtn = (tab) => {
    const active = activeTab === tab.id;
    const Icon = tab.icon;
    return (
      <button
        key={tab.id}
        data-testid={`diff-tab-${tab.id}`}
        onClick={() => handleTabSwitch(tab.id)}
        className={`flex items-center gap-1.5 px-4 py-2.5 text-sm font-semibold rounded-xl transition-all ${
          active
            ? darkMode
              ? 'bg-slate-700 text-white shadow-sm'
              : 'bg-white text-slate-900 shadow-sm border border-slate-200'
            : darkMode
              ? 'text-slate-400 hover:text-slate-200'
              : 'text-slate-500 hover:text-slate-700'
        }`}
      >
        <Icon className="h-3.5 w-3.5" />
        {tab.label}
      </button>
    );
  };

  return (
    <div
      data-testid="diff-panel"
      className={`rounded-2xl border overflow-hidden ${
        darkMode ? 'border-slate-700 bg-slate-900' : 'border-slate-200 bg-white'
      }`}
    >
      {/* Header */}
      <div className={`px-4 py-3 border-b ${
        darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-100 bg-slate-50'
      }`}>
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-1 p-1 rounded-xl">
            {TABS.map(tabBtn)}
            {/* Transition pending indicator */}
            {isTabPending && (
              <Loader2 className="h-3.5 w-3.5 text-indigo-400 animate-spin ml-2" />
            )}
          </div>
          <CopyButton text={best_prompt} darkMode={darkMode} label="Copy Optimized" testId="copy-optimized" />
        </div>
      </div>

      {/* Body */}
      <div className={`p-4 ${isTabPending ? 'opacity-70 transition-opacity' : ''}`}>
        <div data-testid="roi-card">
          <ROIIndicators result={result} darkMode={darkMode} />
          <ExplainChangesPanel result={result} darkMode={darkMode} />
        </div>

        {/* Tab content */}
        {activeTab === 'diff' && (
          <div data-testid="tab-content-diff">
            <Suspense fallback={
              <div className={`flex items-center justify-center h-40 rounded-2xl ${
                darkMode ? 'bg-slate-800' : 'bg-slate-50'
              }`}>
                <div className="flex items-center gap-2 text-sm text-slate-500">
                  <GitCompare className="h-4 w-4 animate-pulse" />
                  Loading diff viewer...
                </div>
              </div>
            }>
              <DiffViewer
                oldValue={raw_prompt}
                newValue={best_prompt}
                darkMode={darkMode}
                title="Prompt Optimization"
              />
            </Suspense>
          </div>
        )}

        {activeTab === 'optimized' && (
          <div
            data-testid="tab-content-optimized"
            className={`rounded-2xl p-4 font-mono text-sm leading-7 whitespace-pre-wrap ${
              darkMode ? 'bg-slate-800 text-slate-200' : 'bg-slate-50 text-slate-800'
            }`}
          >
            {best_prompt}
          </div>
        )}

        {activeTab === 'raw' && (
          <div
            data-testid="tab-content-raw"
            className={`rounded-2xl p-4 font-mono text-sm leading-7 whitespace-pre-wrap ${
              darkMode ? 'bg-slate-800/60 text-slate-400' : 'bg-slate-50 text-slate-600'
            }`}
          >
            {raw_prompt}
          </div>
        )}
      </div>
    </div>
  );
};

export default PromptDiffPanel;
