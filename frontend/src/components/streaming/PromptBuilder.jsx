import React, { memo, useDeferredValue } from "react";
import { Copy, Replace, PencilLine } from "lucide-react";
import DiffViewer from "./DiffViewer";

const PromptBuilder = memo(function PromptBuilder({ originalPrompt, optimizedPrompt, isStreaming, onCopy, onReplace, onEdit }) {
  const deferredPrompt = useDeferredValue(optimizedPrompt || "");

  return (
    <section className="rounded-3xl border border-slate-200 bg-white/90 p-5 shadow-sm backdrop-blur dark:border-slate-700 dark:bg-slate-900/80">
      <div className="flex items-center justify-between gap-3">
        <div>
          <p className="text-xs uppercase tracking-[0.2em] text-slate-500 dark:text-slate-400">Prompt Builder</p>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-white">Live optimized prompt</h2>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={onCopy} className="inline-flex items-center gap-2 rounded-full bg-slate-100 px-3 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700">
            <Copy className="h-3.5 w-3.5" /> Copy
          </button>
          <button type="button" onClick={onReplace} className="inline-flex items-center gap-2 rounded-full bg-indigo-600 px-3 py-2 text-xs font-semibold text-white transition hover:bg-indigo-700">
            <Replace className="h-3.5 w-3.5" /> Replace
          </button>
          <button type="button" onClick={onEdit} className="inline-flex items-center gap-2 rounded-full bg-slate-900 px-3 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 dark:bg-slate-700 dark:hover:bg-slate-600">
            <PencilLine className="h-3.5 w-3.5" /> Edit
          </button>
        </div>
      </div>

      <div className="mt-4 rounded-2xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-700 dark:bg-slate-950/70">
        <div className="mb-2 flex items-center gap-2 text-xs uppercase tracking-[0.18em] text-slate-500 dark:text-slate-400">
          <span className={`h-2 w-2 rounded-full ${isStreaming ? "bg-emerald-500" : "bg-slate-400"}`} />
          {isStreaming ? "Typing live" : "Stream paused"}
        </div>
        <pre className="whitespace-pre-wrap break-words text-sm leading-6 text-slate-800 dark:text-slate-200">
          {deferredPrompt}
          {isStreaming ? <span className="inline-block animate-pulse align-middle">|</span> : null}
        </pre>
      </div>

      <div className="mt-4">
        <DiffViewer originalPrompt={originalPrompt} optimizedPrompt={optimizedPrompt} />
      </div>
    </section>
  );
});

export default PromptBuilder;
