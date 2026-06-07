/**
 * LiveEstimator — reactive cost/token/latency preview
 * Updates as the user types their prompt. Gives real-time
 * system feedback so the UI feels intelligent.
 */
import { useMemo } from 'react';
import { motion } from 'framer-motion';
import { Zap, Clock, DollarSign, Hash, TrendingDown } from 'lucide-react';

/* Rough token estimation: ~0.75 tokens per word */
const estimateTokens = (text) => {
  if (!text?.trim()) return 0;
  const words = text.trim().split(/\s+/).length;
  return Math.ceil(words * 0.75);
};

/* Cost in USD per token (rough GPT-4o-mini baseline) */
const COST_PER_TOKEN = 0.00000015;
const LATENCY_BASE_MS = 600;
const LATENCY_PER_TOKEN_MS = 0.8;

const CONFIDENCE_THRESHOLDS = [
  { min: 0,    label: 'Too short',     color: 'text-slate-400', pct: 15 },
  { min: 20,   label: 'Needs context', color: 'text-amber-600',  pct: 35 },
  { min: 50,   label: 'Good start',    color: 'text-sky-600',    pct: 55 },
  { min: 100,  label: 'Solid prompt',  color: 'text-indigo-600', pct: 72 },
  { min: 200,  label: 'High detail',   color: 'text-emerald-600',pct: 88 },
  { min: 350,  label: 'Expert-level',  color: 'text-emerald-700',pct: 97 },
];

function getConfidence(tokens) {
  let conf = CONFIDENCE_THRESHOLDS[0];
  for (const t of CONFIDENCE_THRESHOLDS) {
    if (tokens >= t.min) conf = t;
  }
  return conf;
}

const LiveEstimator = ({ promptText, darkMode }) => {
  const stats = useMemo(() => {
    const tokens  = estimateTokens(promptText);
    const cost    = tokens * COST_PER_TOKEN;
    const latency = LATENCY_BASE_MS + tokens * LATENCY_PER_TOKEN_MS;
    const conf    = getConfidence(tokens);
    return { tokens, cost, latency, conf };
  }, [promptText]);

  const hasContent = stats.tokens > 0;

  const items = [
    {
      icon: Hash,
      label: 'Tokens',
      value: hasContent ? stats.tokens.toLocaleString() : '—',
      sub: 'estimated',
    },
    {
      icon: DollarSign,
      label: 'Est. Cost',
      value: hasContent ? `$${(stats.cost * 1000).toFixed(4)}m` : '—',
      sub: 'per 1k calls: ' + (hasContent ? `$${(stats.cost * 1000).toFixed(3)}` : '—'),
    },
    {
      icon: Clock,
      label: 'Latency',
      value: hasContent ? `~${Math.round(stats.latency)}ms` : '—',
      sub: 'time to first token',
    },
    {
      icon: Zap,
      label: 'Confidence',
      value: hasContent ? stats.conf.label : 'Start typing',
      sub: null,
      accent: hasContent ? stats.conf.color : null,
    },
  ];

  return (
    <motion.div
      initial={{ opacity: 0, height: 0 }}
      animate={{ opacity: hasContent ? 1 : 0.5, height: 'auto' }}
      transition={{ duration: 0.25, ease: [0.16, 1, 0.3, 1] }}
      className={`rounded-xl border px-4 py-3 ${
        darkMode
          ? 'border-white/06 bg-white/2'
          : 'border-slate-200 bg-slate-50/80'
      }`}
    >
      {/* Confidence bar */}
      {hasContent && (
        <div className="mb-3">
          <div className="progress-track">
            <motion.div
              className="progress-fill"
              initial={{ width: 0 }}
              animate={{ width: `${stats.conf.pct}%` }}
              transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
            />
          </div>
        </div>
      )}

      {/* Metrics row */}
      <div className="grid grid-cols-4 gap-0 divide-x divide-slate-200/60 dark:divide-white/06">
        {items.map(({ icon: Icon, label, value, sub, accent }) => (
          <div key={label} className="px-3 first:pl-0 last:pr-0">
            <div className="flex items-center gap-1.5 mb-0.5">
              <Icon className={`h-3 w-3 ${darkMode ? 'text-slate-600' : 'text-slate-400'}`} />
              <span className={`text-[10px] font-semibold uppercase tracking-wider ${darkMode ? 'text-slate-600' : 'text-slate-400'}`}>
                {label}
              </span>
            </div>
            <p className={`text-[13px] font-semibold ${accent || (darkMode ? 'text-slate-200' : 'text-slate-800')}`}>
              {value}
            </p>
            {sub && (
              <p className={`text-[10px] mt-0.5 ${darkMode ? 'text-slate-600' : 'text-slate-400'}`}>
                {sub}
              </p>
            )}
          </div>
        ))}
      </div>
    </motion.div>
  );
};

export default LiveEstimator;
