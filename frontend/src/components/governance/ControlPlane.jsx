/**
 * Control Plane — Safe governance controls with preview + apply.
 * All changes rate-limited, preview shows impact before applying.
 */
import { useState } from 'react';
import { governanceApi } from '../../lib/governanceApi';
import { useOverview } from '../../hooks/useGovernance';
import { Panel, SectionHeader, Badge, ProgressBar, Skeleton, fmt } from './GovShared';

const MODES = [
  {
    id: 'QUALITY',
    label: 'Quality',
    icon: '🏆',
    desc: 'Preserve output quality above all. No model downgrade, minimal compression.',
    color: 'violet',
  },
  {
    id: 'BALANCED',
    label: 'Balanced',
    icon: '⚖️',
    desc: 'Balanced tradeoff between quality and cost. Default for production.',
    color: 'indigo',
  },
  {
    id: 'COST_SAVER',
    label: 'Cost Saver',
    icon: '💰',
    desc: 'Maximize cost efficiency. Higher compression, lower similarity bar.',
    color: 'amber',
  },
];

const MODE_PRESETS = {
  QUALITY: { compression_cap: 0.10, similarity_threshold: 0.97, router_confidence_min: 0.80 },
  BALANCED: { compression_cap: 0.30, similarity_threshold: 0.92, router_confidence_min: 0.60 },
  COST_SAVER: { compression_cap: 0.50, similarity_threshold: 0.88, router_confidence_min: 0.40 },
};

function Slider({ label, value, min, max, step, onChange, tooltip }) {
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <label className="text-sm text-slate-300 font-medium">{label}</label>
        <span className="text-sm text-indigo-300 font-mono">{value.toFixed(2)}</span>
      </div>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={e => onChange(parseFloat(e.target.value))}
        className="w-full h-2 bg-white/10 rounded-full appearance-none cursor-pointer accent-indigo-500"
      />
      {tooltip && <p className="text-xs text-slate-500">{tooltip}</p>}
    </div>
  );
}

function ImpactBadge({ change, label, reverse = false }) {
  if (change === 0 || change == null) return null;
  const positive = reverse ? change < 0 : change > 0;
  return (
    <div className={`text-xs px-2 py-1 rounded-lg ${positive ? 'bg-emerald-500/20 text-emerald-300' : 'bg-rose-500/20 text-rose-300'}`}>
      {positive ? '↑' : '↓'} {label}: {Math.abs(change).toFixed(1)}%
    </div>
  );
}

export default function ControlPlane() {
  const { data: overview, refresh: refreshOverview } = useOverview(0); // no auto-poll

  const [selectedMode, setSelectedMode] = useState('BALANCED');
  const [sliders, setSliders] = useState(MODE_PRESETS.BALANCED);
  const [preview, setPreview] = useState(null);
  const [applying, setApplying] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [toast, setToast] = useState(null);

  const showToast = (msg, type = 'success') => {
    setToast({ msg, type });
    setTimeout(() => setToast(null), 4000);
  };

  const handleModeSelect = (mode) => {
    setSelectedMode(mode);
    setSliders(MODE_PRESETS[mode]);
    setPreview(null);
  };

  const handlePreview = async () => {
    setPreviewing(true);
    try {
      const result = await governanceApi.previewChange({
        mode: selectedMode,
        ...sliders,
      });
      setPreview(result);
    } catch (err) {
      showToast(err.message, 'error');
    } finally {
      setPreviewing(false);
    }
  };

  const handleApply = async () => {
    setApplying(true);
    try {
      await governanceApi.applyChange({
        mode: selectedMode,
        ...sliders,
        changed_by: 'dashboard',
      });
      showToast('✓ Settings applied successfully');
      setPreview(null);
      refreshOverview();
    } catch (err) {
      showToast(`✗ ${err.message}`, 'error');
    } finally {
      setApplying(false);
    }
  };

  const current = overview?.policy || {};

  return (
    <div className="space-y-6">
      <SectionHeader
        title="Control Plane"
        sub="Governance settings — all changes are rate-limited and audited"
        badge="Rate-limited: 1/min"
      />

      {toast && (
        <div className={`rounded-xl px-4 py-3 text-sm font-medium ${
          toast.type === 'error' ? 'bg-rose-500/20 text-rose-300 border border-rose-500/30' : 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
        }`}>
          {toast.msg}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Mode selector */}
        <Panel>
          <SectionHeader title="Execution Mode" sub="Choose quality/cost tradeoff preset" />
          <div className="space-y-3">
            {MODES.map(m => (
              <button
                key={m.id}
                onClick={() => handleModeSelect(m.id)}
                className={`w-full text-left rounded-xl p-4 border transition-all duration-200 ${
                  selectedMode === m.id
                    ? 'border-indigo-500/60 bg-indigo-500/15'
                    : 'border-white/10 bg-white/5 hover:border-white/20'
                }`}
              >
                <div className="flex items-center gap-3">
                  <span className="text-xl">{m.icon}</span>
                  <div className="flex-1">
                    <div className="text-white font-semibold text-sm">{m.label}</div>
                    <div className="text-xs text-slate-400 mt-0.5">{m.desc}</div>
                  </div>
                  {selectedMode === m.id && (
                    <span className="text-indigo-400 text-sm">✓</span>
                  )}
                </div>
              </button>
            ))}
          </div>
        </Panel>

        {/* Sliders */}
        <Panel>
          <SectionHeader title="Fine-Tune Settings" sub="Override preset values" />
          <div className="space-y-6">
            <Slider
              label="Compression Cap"
              value={sliders.compression_cap}
              min={0}
              max={0.6}
              step={0.01}
              onChange={v => setSliders(s => ({ ...s, compression_cap: v }))}
              tooltip="Max allowed compression ratio. Lower = better quality, higher cost."
            />
            <Slider
              label="Cache Similarity Threshold"
              value={sliders.similarity_threshold}
              min={0.80}
              max={0.99}
              step={0.01}
              onChange={v => setSliders(s => ({ ...s, similarity_threshold: v }))}
              tooltip="Minimum cosine similarity for a cache hit. Higher = stricter matching."
            />
            <Slider
              label="Router Confidence Minimum"
              value={sliders.router_confidence_min}
              min={0.0}
              max={1.0}
              step={0.05}
              onChange={v => setSliders(s => ({ ...s, router_confidence_min: v }))}
              tooltip="Minimum router confidence to apply a tier change. Higher = more stable."
            />
          </div>

          {/* Current values */}
          {Object.keys(current).length > 0 && (
            <div className="mt-6 pt-4 border-t border-white/10">
              <p className="text-xs text-slate-500 mb-3 uppercase tracking-wider">Current (live)</p>
              <div className="grid grid-cols-3 gap-2 text-center">
                {[
                  ['Compression', fmt.pct(current.compression_cap)],
                  ['Similarity', fmt.round3(current.similarity_threshold)],
                  ['Confidence', fmt.round2(current.router_confidence_min)],
                ].map(([k, v]) => (
                  <div key={k} className="bg-white/5 rounded-lg py-2">
                    <div className="text-xs text-slate-400">{k}</div>
                    <div className="text-sm text-white font-mono">{v}</div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </Panel>
      </div>

      {/* Preview */}
      {preview && (
        <Panel className="border-indigo-500/30">
          <SectionHeader title="Impact Preview" sub="Estimated effect of these settings" />
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-4">
            {[
              { label: 'Cost Change', val: preview.estimated_impact?.cost_change_pct, suffix: '%', good: true },
              { label: 'Cache Hit Rate Δ', val: preview.estimated_impact?.cache_hit_rate_change_pct, suffix: '%', good: true },
              { label: 'Quality Risk', val: preview.estimated_impact?.quality_risk },
              { label: 'Routing Stability', val: preview.estimated_impact?.routing_stability_change },
            ].map(({ label, val, suffix, good }) => (
              <div key={label} className="bg-white/5 rounded-xl p-3">
                <div className="text-xs text-slate-400 mb-1">{label}</div>
                <div className={`text-sm font-semibold ${
                  typeof val === 'number' && val > 0 ? (good ? 'text-emerald-300' : 'text-rose-300') : 'text-white'
                }`}>
                  {val != null ? (typeof val === 'number' ? `${val > 0 ? '+' : ''}${val}${suffix || ''}` : val) : '—'}
                </div>
              </div>
            ))}
          </div>
          {!preview.rate_limit_ok && (
            <div className="bg-amber-500/15 border border-amber-500/30 rounded-xl px-4 py-3 text-sm text-amber-300">
              ⚠ Rate limit active — change cannot be applied yet. Wait for cooldown.
            </div>
          )}
        </Panel>
      )}

      {/* Action buttons */}
      <div className="flex gap-3">
        <button
          onClick={handlePreview}
          disabled={previewing}
          className="px-6 py-2.5 rounded-xl bg-white/10 text-white hover:bg-white/15 transition-all text-sm font-medium border border-white/10 disabled:opacity-50"
        >
          {previewing ? 'Previewing…' : 'Preview Impact'}
        </button>
        <button
          onClick={handleApply}
          disabled={applying || (preview && !preview.rate_limit_ok)}
          className="px-6 py-2.5 rounded-xl bg-indigo-500 text-white hover:bg-indigo-400 transition-all text-sm font-medium disabled:opacity-50"
        >
          {applying ? 'Applying…' : 'Apply Settings'}
        </button>
      </div>
    </div>
  );
}
