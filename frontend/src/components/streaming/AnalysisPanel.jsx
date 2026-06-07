import React, { memo } from "react";
import { Activity, AlertTriangle, Sparkles } from "lucide-react";

const AnalysisPanel = memo(function AnalysisPanel({ analysisText, analysisSnapshot, systemNotice, trustMode, connectionState, lastEventId }) {
  const missingFields = Array.isArray(analysisSnapshot?.missing_fields) ? analysisSnapshot.missing_fields : [];

  return (
    <section className="rounded-3xl border border-slate-200 bg-white/90 p-5 shadow-sm backdrop-blur dark:border-slate-700 dark:bg-slate-900/80">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <span className="rounded-full bg-amber-100 p-2 text-amber-700 dark:bg-amber-500/10 dark:text-amber-300">
            <Activity className="h-4 w-4" />
          </span>
          <div>
            <p className="text-xs uppercase tracking-[0.2em] text-slate-500 dark:text-slate-400">Analysis</p>
            <h2 className="text-lg font-semibold text-slate-900 dark:text-white">Analyzing...</h2>
          </div>
        </div>
        <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">{connectionState.toUpperCase()} · #{Math.max(0, lastEventId)}</span>
      </div>

      {systemNotice ? (
        <div className={`mt-4 rounded-2xl border px-4 py-3 text-sm ${trustMode === "degraded" ? "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-500/20 dark:bg-amber-500/10 dark:text-amber-100" : "border-slate-200 bg-slate-50 text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"}`}>
          {trustMode === "degraded" ? <AlertTriangle className="mr-2 inline h-4 w-4" /> : <Sparkles className="mr-2 inline h-4 w-4" />}
          {systemNotice}
        </div>
      ) : null}

      <div className="mt-5 space-y-4">
        {analysisSnapshot ? (
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="rounded-2xl bg-slate-50 p-4 dark:bg-slate-800">
              <p className="text-xs uppercase tracking-[0.18em] text-slate-500 dark:text-slate-400">Task</p>
              <p className="mt-1 text-sm font-medium text-slate-900 dark:text-white">{analysisSnapshot.task_type?.replaceAll("_", " ") || "Unknown"}</p>
            </div>
            <div className="rounded-2xl bg-slate-50 p-4 dark:bg-slate-800">
              <p className="text-xs uppercase tracking-[0.18em] text-slate-500 dark:text-slate-400">Domain</p>
              <p className="mt-1 text-sm font-medium text-slate-900 dark:text-white">{analysisSnapshot.domain || "General"}</p>
            </div>
            <div className="rounded-2xl bg-slate-50 p-4 dark:bg-slate-800">
              <p className="text-xs uppercase tracking-[0.18em] text-slate-500 dark:text-slate-400">Tone</p>
              <p className="mt-1 text-sm font-medium text-slate-900 dark:text-white">{analysisSnapshot.tone || "Auto"}</p>
            </div>
            <div className="rounded-2xl bg-slate-50 p-4 dark:bg-slate-800">
              <p className="text-xs uppercase tracking-[0.18em] text-slate-500 dark:text-slate-400">Output</p>
              <p className="mt-1 text-sm font-medium text-slate-900 dark:text-white">{analysisSnapshot.output_format || "Auto-detect"}</p>
            </div>
          </div>
        ) : null}

        {missingFields.length > 0 ? (
          <div className="rounded-2xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900 dark:border-amber-500/20 dark:bg-amber-500/10 dark:text-amber-100">
            <p className="font-semibold">Missing context</p>
            <ul className="mt-2 list-disc space-y-1 pl-5">
              {missingFields.map((field) => <li key={field}>{String(field).replaceAll("_", " ")}</li>)}
            </ul>
          </div>
        ) : null}

        <div className="rounded-2xl border border-slate-200 bg-slate-50 p-4 text-sm leading-6 text-slate-700 dark:border-slate-700 dark:bg-slate-950/70 dark:text-slate-300">
          {analysisText || "Streaming analysis will appear here as the job progresses."}
        </div>
      </div>
    </section>
  );
});

export default AnalysisPanel;
