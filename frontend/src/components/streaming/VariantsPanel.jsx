import React, { memo } from "react";
import { Layers3, Sparkles } from "lucide-react";

const VariantsPanel = memo(function VariantsPanel({ variants = [] }) {
  return (
    <section className="rounded-3xl border border-slate-200 bg-white/90 p-5 shadow-sm backdrop-blur dark:border-slate-700 dark:bg-slate-900/80">
      <div className="flex items-center gap-2">
        <span className="rounded-full bg-cyan-100 p-2 text-cyan-700 dark:bg-cyan-500/10 dark:text-cyan-300">
          <Layers3 className="h-4 w-4" />
        </span>
        <div>
          <p className="text-xs uppercase tracking-[0.2em] text-slate-500 dark:text-slate-400">Variants</p>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-white">Progressive options</h2>
        </div>
      </div>

      <div className="mt-4 grid gap-3">
        {variants.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-200 bg-slate-50 p-4 text-sm text-slate-500 dark:border-slate-700 dark:bg-slate-950/70 dark:text-slate-400">
            Variants will appear as the stream converges.
          </div>
        ) : variants.map((variant, index) => (
          <article key={`${variant.name || "variant"}-${index}`} className="rounded-2xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-700 dark:bg-slate-950/70">
            <div className="flex items-center justify-between gap-3">
              <h3 className="font-semibold text-slate-900 dark:text-white">{variant.name || `Variant ${index + 1}`}</h3>
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2.5 py-1 text-xs font-semibold text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300">
                <Sparkles className="h-3 w-3" /> {variant.score ?? "--"}
              </span>
            </div>
            <p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-slate-700 dark:text-slate-300">{variant.prompt || variant.text || "Waiting for content..."}</p>
          </article>
        ))}
      </div>
    </section>
  );
});

export default VariantsPanel;
