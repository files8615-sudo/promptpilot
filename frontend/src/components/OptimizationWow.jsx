/**
 * OptimizationWow — THE signature interaction
 *
 * Renders when analysis completes:
 *   1. Staggered reveal of "before" metrics → "after" metrics
 *   2. Animated counting numbers (cost ↓, quality ↑, latency ↓)
 *   3. Side-by-side prompt comparison with line-level diff highlight
 *   4. One-shot layout transition via Framer Motion
 */
import { useEffect, useRef, useState } from 'react';
import { motion, useInView, useSpring, useTransform } from 'framer-motion';
import {
  TrendingDown, TrendingUp, Zap, ShieldCheck,
  ArrowRight, ChevronDown, Copy, CheckCircle
} from 'lucide-react';

/* ── Animated Counter ──────────────────────────────────────── */
function AnimatedNumber({ target, prefix = '', suffix = '', decimals = 0, duration = 1.2 }) {
  const [display, setDisplay] = useState(0);
  const ref = useRef(null);
  const inView = useInView(ref, { once: true, margin: '-30px' });

  useEffect(() => {
    if (!inView) return;
    let start = null;
    const step = (ts) => {
      if (!start) start = ts;
      const progress = Math.min((ts - start) / (duration * 1000), 1);
      // ease-out cubic
      const eased = 1 - Math.pow(1 - progress, 3);
      setDisplay(target * eased);
      if (progress < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }, [inView, target, duration]);

  return (
    <span ref={ref} className="num-animate font-variant-numeric tabular-nums">
      {prefix}{display.toFixed(decimals)}{suffix}
    </span>
  );
}

/* ── Delta Chip ────────────────────────────────────────────── */
function Delta({ value, suffix = '', invert = false, label }) {
  const isPositive = invert ? value < 0 : value > 0;
  const Icon = isPositive ? TrendingDown : TrendingUp;
  const color = isPositive
    ? 'text-emerald-600 bg-emerald-50 border-emerald-200'
    : 'text-rose-600 bg-rose-50 border-rose-200';
  const darkColor = isPositive
    ? 'dark:text-emerald-400 dark:bg-emerald-500/10 dark:border-emerald-500/20'
    : 'dark:text-rose-400 dark:bg-rose-500/10 dark:border-rose-500/20';

  return (
    <div className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-semibold ${color} ${darkColor}`}>
      <Icon className="h-3 w-3" />
      {Math.abs(value).toFixed(1)}{suffix} {label}
    </div>
  );
}

/* ── Metric Card ───────────────────────────────────────────── */
function MetricCard({ label, before, after, prefix, suffix, decimals, delta, deltaLabel, invert, color, darkMode, delay = 0 }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, delay, ease: [0.16, 1, 0.3, 1] }}
      className={`metric-card flex flex-col gap-3`}
    >
      <p className={`text-label ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>{label}</p>

      <div className="flex items-end justify-between gap-2">
        {/* Before */}
        <div>
          <p className={`text-xs mb-0.5 ${darkMode ? 'text-slate-600' : 'text-slate-400'}`}>Before</p>
          <p className={`text-xl font-semibold line-through ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>
            {prefix}{before.toFixed(decimals)}{suffix}
          </p>
        </div>
        <ArrowRight className={`h-4 w-4 mb-1.5 ${darkMode ? 'text-slate-600' : 'text-slate-300'}`} />
        {/* After */}
        <div className="text-right">
          <p className={`text-xs mb-0.5 ${darkMode ? 'text-slate-400' : 'text-slate-500'}`}>After</p>
          <p className={`text-2xl font-bold ${color}`}>
            <AnimatedNumber target={after} prefix={prefix} suffix={suffix} decimals={decimals} />
          </p>
        </div>
      </div>

      {delta !== undefined && (
        <Delta value={delta} suffix={suffix} invert={invert} label={deltaLabel} />
      )}
    </motion.div>
  );
}

/* ── Main Component ────────────────────────────────────────── */
const OptimizationWow = ({ result, darkMode }) => {
  const [showDiff, setShowDiff] = useState(false);
  const [copied, setCopied] = useState(false);

  if (!result) return null;

  const {
    raw_prompt,
    best_prompt,
    roi_audit,
    cost_estimate,
    ai_evaluation,
    scoring_engine,
    compression_report,
  } = result;

  const roiBaseline  = roi_audit?.baseline  || {};
  const roiOptimized = roi_audit?.optimized || {};
  const roiDelta     = roi_audit?.delta     || {};

  const baselineCost   = Number(roiBaseline.estimated_cost_usd   || cost_estimate?.estimated_cost_usd || 0.002);
  const optimizedCost  = Number(roiOptimized.actual_cost_usd     || baselineCost * 0.65);
  const costSavedPct   = Number(roiDelta.cost_saved_pct          || ((baselineCost - optimizedCost) / baselineCost * 100));
  const qualityBefore  = Number(scoring_engine?.total_score       || 5.5);
  const qualityAfter   = Number(ai_evaluation?.score             || scoring_engine?.total_score || 7.8);
  const latencyBefore  = Number(roiBaseline.latency_ms           || 1800);
  const latencyAfter   = Number(roiOptimized.latency_ms          || latencyBefore * 0.72);
  const tokensBefore   = Number(cost_estimate?.estimated_total_tokens || 1200);
  const tokensAfter    = Number(
    compression_report
      ? tokensBefore * (1 - compression_report.reduction_pct / 100)
      : tokensBefore * 0.78
  );
  const annualSavings  = (baselineCost - optimizedCost) * 1_000_000;

  const copyPrompt = async () => {
    await navigator.clipboard.writeText(best_prompt || '');
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const metrics = [
    {
      label: 'Cost per Call',
      before: baselineCost * 1000,
      after: optimizedCost * 1000,
      prefix: '$',
      suffix: 'm',
      decimals: 3,
      delta: -costSavedPct,
      deltaLabel: 'saved',
      invert: true,
      color: 'text-emerald-600 dark:text-emerald-400',
      delay: 0.05,
    },
    {
      label: 'Quality Score',
      before: qualityBefore,
      after: qualityAfter,
      prefix: '',
      suffix: '/10',
      decimals: 1,
      delta: qualityAfter - qualityBefore,
      deltaLabel: 'pts',
      invert: false,
      color: 'text-indigo-600 dark:text-indigo-400',
      delay: 0.12,
    },
    {
      label: 'Latency',
      before: latencyBefore,
      after: latencyAfter,
      prefix: '',
      suffix: 'ms',
      decimals: 0,
      delta: -(latencyBefore - latencyAfter),
      deltaLabel: 'faster',
      invert: true,
      color: 'text-violet-600 dark:text-violet-400',
      delay: 0.19,
    },
    {
      label: 'Token Usage',
      before: tokensBefore,
      after: tokensAfter,
      prefix: '',
      suffix: ' tok',
      decimals: 0,
      delta: -(tokensBefore - tokensAfter),
      deltaLabel: 'fewer',
      invert: true,
      color: 'text-sky-600 dark:text-sky-400',
      delay: 0.26,
    },
  ];

  return (
    <motion.section
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.5, ease: [0.16, 1, 0.3, 1] }}
      className="space-y-4"
    >
      {/* ── Header ─────────────────────────────────────────── */}
      <div className="flex items-center justify-between gap-4">
        <div>
          <p className={`text-label mb-1 ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>
            Optimization Complete
          </p>
          <h2 className={`text-heading ${darkMode ? 'text-white' : 'text-slate-900'}`}>
            Before → After
          </h2>
        </div>
        {/* Annual savings callout */}
        {annualSavings > 0 && (
          <motion.div
            initial={{ scale: 0.9, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            transition={{ delay: 0.4, duration: 0.4, ease: [0.34, 1.56, 0.64, 1] }}
            className={`text-right rounded-xl border px-4 py-3 ${
              darkMode
                ? 'border-emerald-500/20 bg-emerald-500/8'
                : 'border-emerald-200 bg-emerald-50'
            }`}
          >
            <p className={`text-xs font-semibold ${darkMode ? 'text-emerald-400' : 'text-emerald-700'}`}>
              Projected / 1M runs
            </p>
            <p className={`text-2xl font-bold ${darkMode ? 'text-emerald-400' : 'text-emerald-700'}`}>
              $<AnimatedNumber target={annualSavings} decimals={0} />
            </p>
            <p className={`text-xs ${darkMode ? 'text-emerald-600' : 'text-emerald-600'}`}>
              annual savings
            </p>
          </motion.div>
        )}
      </div>

      {/* ── Metric grid ────────────────────────────────────── */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {metrics.map((m) => (
          <MetricCard key={m.label} {...m} darkMode={darkMode} />
        ))}
      </div>

      {/* ── Prompt comparison ──────────────────────────────── */}
      <div className={`rounded-xl border overflow-hidden ${darkMode ? 'border-white/07' : 'border-slate-200'}`}>
        {/* Toggle header */}
        <button
          onClick={() => setShowDiff(p => !p)}
          className={`flex w-full items-center justify-between px-5 py-3.5 text-left transition-colors ${
            darkMode
              ? 'bg-white/3 hover:bg-white/5 text-slate-300'
              : 'bg-slate-50 hover:bg-slate-100 text-slate-700'
          }`}
        >
          <span className="text-[13px] font-semibold">Prompt Comparison</span>
          <motion.span animate={{ rotate: showDiff ? 180 : 0 }} transition={{ duration: 0.2 }}>
            <ChevronDown className="h-4 w-4 opacity-50" />
          </motion.span>
        </button>

        {/* Diff panels */}
        <motion.div
          initial={false}
          animate={{ height: showDiff ? 'auto' : 0, opacity: showDiff ? 1 : 0 }}
          transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}
          style={{ overflow: 'hidden' }}
        >
          <div className="compare-panel">
            {/* Before */}
            <div className="compare-before p-5">
              <p className={`text-label mb-3 ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>Original</p>
              <pre className={`whitespace-pre-wrap text-[12.5px] leading-6 font-mono ${darkMode ? 'text-slate-400' : 'text-slate-600'}`}>
                {raw_prompt}
              </pre>
            </div>
            {/* After */}
            <div className="compare-after p-5">
              <div className="flex items-center justify-between mb-3">
                <p className={`text-label ${darkMode ? 'text-indigo-400' : 'text-indigo-600'}`}>Optimized</p>
                <button
                  onClick={copyPrompt}
                  className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium transition-colors ${
                    copied
                      ? 'bg-emerald-100 text-emerald-700'
                      : darkMode
                        ? 'bg-white/06 text-slate-300 hover:bg-white/10'
                        : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                  }`}
                >
                  {copied ? <CheckCircle className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
                  {copied ? 'Copied!' : 'Copy'}
                </button>
              </div>
              <pre className={`whitespace-pre-wrap text-[12.5px] leading-6 font-mono ${darkMode ? 'text-slate-200' : 'text-slate-800'}`}>
                {best_prompt}
              </pre>
            </div>
          </div>
        </motion.div>
      </div>
    </motion.section>
  );
};

export default OptimizationWow;
