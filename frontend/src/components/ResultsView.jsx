import { Suspense } from 'react';
import AnalysisResults from './AnalysisResults';
import PromptDiffPanel from './PromptDiffPanel';
import OptimizationWow from './OptimizationWow';
import { useFeatureFlag } from '../lib/featureFlags';

/**
 * ResultsView — Elite upgrade.
 * OptimizationWow leads with animated before/after numbers.
 * Then PromptDiffPanel, then full AnalysisResults.
 */
const ResultsView = ({
  analysisResult,
  historyItems,
  savedPrompts,
  onRegenerate,
  onRefineWithFeedback,
  onSaveToLibrary,
  onExportMarkdown,
  onSubmitFeedback,
  onApplyTemplate,
  onSendToABTest,
  previewMode = false,
  onRequireLogin,
  onViewHistoryItem,
  darkMode
}) => {
  const diffEnabled = useFeatureFlag('DIFF_VIEWER');

  if (!analysisResult) {
    return (
      <div className="flex flex-col items-center justify-center text-center py-16">
        <div className={`p-5 rounded-2xl mb-4 ${darkMode ? 'bg-slate-800/60' : 'bg-slate-100'}`}>
          <svg className="w-10 h-10 text-slate-400 mx-auto" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5}
              d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z" />
          </svg>
        </div>
        <p className={`text-lg font-semibold ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>
          No results yet
        </p>
        <p className={`text-sm mt-1.5 ${darkMode ? 'text-slate-600' : 'text-slate-400'}`}>
          Run a prompt analysis to see the before / after comparison
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-5 transition-all duration-300">
      {/* ── Signature interaction: animated cost/quality/latency ── */}
      <OptimizationWow result={analysisResult} darkMode={darkMode} />

      {/* ── Diff panel ─────────────────────────────────────────── */}
      {diffEnabled && analysisResult.raw_prompt && analysisResult.best_prompt && (
        <Suspense fallback={null}>
          <PromptDiffPanel result={analysisResult} darkMode={darkMode} />
        </Suspense>
      )}

      {/* ── Full analysis details ───────────────────────────────── */}
      <AnalysisResults
        result={analysisResult}
        historyItems={historyItems}
        savedPrompts={savedPrompts}
        onRegenerate={onRegenerate}
        onRefineWithFeedback={onRefineWithFeedback}
        onSaveToLibrary={onSaveToLibrary}
        onExportMarkdown={onExportMarkdown}
        onSubmitFeedback={onSubmitFeedback}
        onApplyTemplate={onApplyTemplate}
        onSendToABTest={onSendToABTest}
        previewMode={previewMode}
        onRequireLogin={onRequireLogin}
        onViewHistoryItem={onViewHistoryItem}
        darkMode={darkMode}
      />
    </div>
  );
};

export default ResultsView;