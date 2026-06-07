import React, { memo } from "react";
import { BarChart3, CheckCircle2, ShieldAlert } from "lucide-react";

const ScorePanel = memo(function ScorePanel({ result, scores = [], onSaveToLibrary, onRegenerate, onExportMarkdown }) {
  const scoreValue = scores.length > 0
    ? Math.round(scores.reduce((sum, entry) => sum + Number(entry.total_score || entry.score || 0), 0) / scores.length)
    : Number(result?.analysis?.score || result?.score || 0);

  const partialAvailable = Boolean(result || scores.length > 0);

  return (
    <section className="rounded-3xl border border-slate-200 bg-white/90 p-5 shadow-sm backdrop-blur dark:border-slate-700 dark:bg-slate-900/80">
      <div className="flex items-center gap-2">
        <span className="rounded-full bg-emerald-100 p-2 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300">
          <BarChart3 className="h-4 w-4" />
        </span>
        <div>
          <p className="text-xs uppercase tracking-[0.2em] text-slate-500 dark:text-slate-400">Scores</p>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-white">Final scores and actions</h2>
        </div>
      </div>

      <div className="mt-4 rounded-2xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-700 dark:bg-slate-950/70">
        <div className="flex items-center justify-between gap-3">
          <div>
            <p className="text-xs uppercase tracking-[0.18em] text-slate-500 dark:text-slate-400">Overall score</p>
            <p className="mt-1 text-3xl font-black text-slate-900 dark:text-white">{Number.isFinite(scoreValue) ? `${scoreValue}/10` : "Pending"}</p>
          </div>
          <div className="rounded-full bg-emerald-100 px-3 py-1 text-xs font-semibold text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300">
            {partialAvailable ? "Partial result available" : "Awaiting result"}
          </div>
        </div>

        <div className="mt-4 space-y-2 text-sm text-slate-700 dark:text-slate-300">
          {result?.analysis?.task_type ? <p><strong>Task:</strong> {result.analysis.task_type.replaceAll("_", " ")}</p> : null}
          {result?.analysis?.domain ? <p><strong>Domain:</strong> {result.analysis.domain}</p> : null}
          {result?.analysis?.tone ? <p><strong>Tone:</strong> {result.analysis.tone}</p> : null}
        </div>

        {!partialAvailable ? (
          <div className="mt-4 rounded-2xl border border-dashed border-slate-300 bg-white p-3 text-sm text-slate-500 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-400">
            <ShieldAlert className="mr-2 inline h-4 w-4" />
            Final scoring will appear after the stream closes cleanly.
          </div>
        ) : null}
      </div>

      <div className="mt-4 flex flex-wrap gap-2">
        <button type="button" onClick={onSaveToLibrary} className="rounded-full bg-indigo-600 px-3 py-2 text-xs font-semibold text-white transition hover:bg-indigo-700">Save</button>
        <button type="button" onClick={onRegenerate} className="rounded-full bg-slate-100 px-3 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700">Retry</button>
        <button type="button" onClick={onExportMarkdown} className="rounded-full bg-emerald-600 px-3 py-2 text-xs font-semibold text-white transition hover:bg-emerald-700">Export</button>
        <span className="inline-flex items-center rounded-full bg-slate-100 px-3 py-2 text-xs font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">
          <CheckCircle2 className="mr-1.5 h-3.5 w-3.5" /> Production-safe output
        </span>
      </div>
    </section>
  );
});

export default ScorePanel;
