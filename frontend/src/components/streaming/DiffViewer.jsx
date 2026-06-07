import React, { memo, useMemo } from "react";
import { diffPrompts } from "../../lib/promptDiff";

const DiffViewer = memo(function DiffViewer({ originalPrompt, optimizedPrompt }) {
  const segments = useMemo(() => diffPrompts(originalPrompt, optimizedPrompt), [originalPrompt, optimizedPrompt]);

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-700 dark:bg-slate-900">
      <div className="mb-3 flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold uppercase tracking-[0.18em] text-slate-500 dark:text-slate-400">Diff View</h3>
        <span className="text-xs text-slate-400">Original vs optimized</span>
      </div>
      <div className="rounded-2xl bg-slate-50 p-4 text-sm leading-7 text-slate-800 dark:bg-slate-950 dark:text-slate-200">
        {segments.map((segment, index) => {
          const className = segment.type === "add"
            ? "rounded bg-emerald-100 px-0.5 text-emerald-900 dark:bg-emerald-500/20 dark:text-emerald-100"
            : segment.type === "remove"
              ? "rounded bg-rose-100 px-0.5 text-rose-900 line-through decoration-rose-500/70 dark:bg-rose-500/15 dark:text-rose-100"
              : "";
          return <span key={`${segment.type}-${index}`} className={className}>{segment.text}</span>;
        })}
      </div>
    </div>
  );
});

export default DiffViewer;
