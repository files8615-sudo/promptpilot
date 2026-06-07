import React, { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Settings, Eye, CheckCircle, AlertTriangle, Loader2 } from 'lucide-react';
import { previewControlChange, applyControlChange } from '../../lib/governanceApi';

function Slider({ label, value, onChange, min = 0, max = 1, step = 0.01, fmt = v => v.toFixed(2), description }) {
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <label className="text-sm font-medium text-slate-300">{label}</label>
        <span className="text-sm font-mono text-white bg-slate-800 px-2 py-0.5 rounded-md">{fmt(value)}</span>
      </div>
      {description && <p className="text-xs text-slate-500">{description}</p>}
      <div className="relative">
        <input
          type="range" min={min} max={max} step={step} value={value}
          onChange={e => onChange(parseFloat(e.target.value))}
          className="w-full h-1.5 rounded-full appearance-none cursor-pointer
            bg-slate-700 accent-violet-500"
        />
        <div
          className="absolute top-0 left-0 h-1.5 rounded-full bg-gradient-to-r from-violet-600 to-violet-400 pointer-events-none"
          style={{ width: `${((value - min) / (max - min)) * 100}%` }}
        />
      </div>
      <div className="flex justify-between text-xs text-slate-600">
        <span>{fmt(min)}</span><span>{fmt(max)}</span>
      </div>
    </div>
  );
}

function ModeButton({ mode, current, onClick, description }) {
  const active = mode === current;
  const colors = {
    QUALITY:    active ? 'bg-emerald-900/60 border-emerald-500 text-emerald-300' : 'border-slate-700 text-slate-500',
    BALANCED:   active ? 'bg-blue-900/60 border-blue-500 text-blue-300'       : 'border-slate-700 text-slate-500',
    COST_SAVER: active ? 'bg-amber-900/60 border-amber-500 text-amber-300'    : 'border-slate-700 text-slate-500',
  };
  return (
    <button
      onClick={() => onClick(mode)}
      className={`px-4 py-2.5 rounded-xl border text-sm font-medium transition-all hover:opacity-90 ${colors[mode] || 'border-slate-700 text-slate-400'}`}
    >
      <div>{mode.replace(/_/g, ' ')}</div>
      <div className="text-xs font-normal opacity-70 mt-0.5">{description}</div>
    </button>
  );
}

function ImpactPreview({ preview }) {
  if (!preview) return null;
  const { cost_delta_pct, quality_delta, cache_hit_delta, risk } = preview;
  const riskColor = risk === 'low' ? 'text-emerald-400' : risk === 'medium' ? 'text-amber-400' : 'text-red-400';
  return (
    <div className="mt-4 bg-slate-800/60 border border-slate-700 rounded-xl p-4 space-y-3">
      <div className="flex items-center gap-2 text-sm font-medium text-slate-300">
        <Eye className="w-4 h-4 text-violet-400" />
        Impact Preview
      </div>
      <div className="grid grid-cols-2 gap-3 text-xs">
        {cost_delta_pct !== undefined && (
          <div className="bg-slate-900 rounded-lg p-3">
            <div className="text-slate-500">Cost change</div>
            <div className={`text-base font-bold mt-0.5 ${cost_delta_pct > 0 ? 'text-red-400' : 'text-emerald-400'}`}>
              {cost_delta_pct > 0 ? '+' : ''}{cost_delta_pct.toFixed(1)}%
            </div>
          </div>
        )}
        {quality_delta !== undefined && (
          <div className="bg-slate-900 rounded-lg p-3">
            <div className="text-slate-500">Quality</div>
            <div className={`text-base font-bold mt-0.5 ${quality_delta >= 0 ? 'text-emerald-400' : 'text-red-400'}`}>
              {quality_delta >= 0 ? '+' : ''}{quality_delta.toFixed(2)}
            </div>
          </div>
        )}
        {cache_hit_delta !== undefined && (
          <div className="bg-slate-900 rounded-lg p-3">
            <div className="text-slate-500">Cache hit Δ</div>
            <div className={`text-base font-bold mt-0.5 ${cache_hit_delta >= 0 ? 'text-emerald-400' : 'text-red-400'}`}>
              {cache_hit_delta >= 0 ? '+' : ''}{(cache_hit_delta * 100).toFixed(1)}pp
            </div>
          </div>
        )}
        {risk && (
          <div className="bg-slate-900 rounded-lg p-3">
            <div className="text-slate-500">Risk level</div>
            <div className={`text-base font-bold mt-0.5 capitalize ${riskColor}`}>{risk}</div>
          </div>
        )}
      </div>
      {preview.warning && (
        <div className="flex items-start gap-2 bg-amber-950/40 border border-amber-500/30 rounded-lg px-3 py-2">
          <AlertTriangle className="w-3.5 h-3.5 text-amber-400 mt-0.5 shrink-0" />
          <p className="text-xs text-amber-300">{preview.warning}</p>
        </div>
      )}
    </div>
  );
}

export function ControlPanel({ currentSettings = {}, onApplied }) {
  const [mode, setMode] = useState(currentSettings.mode || 'BALANCED');
  const [compressionCap, setCompressionCap] = useState(currentSettings.compression_cap ?? 0.7);
  const [similarityThreshold, setSimilarityThreshold] = useState(currentSettings.similarity_threshold ?? 0.92);
  const [routerConfidenceMin, setRouterConfidenceMin] = useState(currentSettings.router_confidence_min ?? 0.6);
  const [preview, setPreview] = useState(null);
  const [applied, setApplied] = useState(false);

  const payload = { mode, compression_cap: compressionCap, similarity_threshold: similarityThreshold, router_confidence_min: routerConfidenceMin };

  const previewMut = useMutation({
    mutationFn: () => previewControlChange(payload),
    onSuccess: (data) => setPreview(data),
  });

  const applyMut = useMutation({
    mutationFn: () => applyControlChange({ ...payload, changed_by: 'dashboard' }),
    onSuccess: () => {
      setApplied(true);
      setPreview(null);
      onApplied?.();
      setTimeout(() => setApplied(false), 3000);
    },
  });

  const dirty = (
    mode !== (currentSettings.mode || 'BALANCED') ||
    compressionCap !== (currentSettings.compression_cap ?? 0.7) ||
    similarityThreshold !== (currentSettings.similarity_threshold ?? 0.92) ||
    routerConfidenceMin !== (currentSettings.router_confidence_min ?? 0.6)
  );

  return (
    <div className="bg-slate-900 border border-slate-700/50 rounded-2xl p-6 space-y-6">
      <div className="flex items-center gap-2">
        <Settings className="w-4 h-4 text-violet-400" />
        <h3 className="text-sm font-semibold text-white">Control Panel</h3>
        <span className="ml-auto text-xs text-slate-500">All changes go through PolicyEngine → rate-limited</span>
      </div>

      {/* Mode selector */}
      <div className="space-y-2">
        <label className="text-sm font-medium text-slate-300">Policy Mode</label>
        <div className="grid grid-cols-3 gap-2">
          {['QUALITY', 'BALANCED', 'COST_SAVER'].map(m => (
            <ModeButton key={m} mode={m} current={mode} onClick={setMode}
              description={{ QUALITY: 'Max quality', BALANCED: 'Balanced', COST_SAVER: 'Minimize cost' }[m]}
            />
          ))}
        </div>
      </div>

      {/* Sliders */}
      <div className="space-y-5 pt-2">
        <Slider
          label="Compression Cap"
          value={compressionCap}
          onChange={v => { setCompressionCap(v); setPreview(null); }}
          min={0} max={1} step={0.05}
          fmt={v => `${(v * 100).toFixed(0)}%`}
          description="Maximum allowed token compression ratio. Lower = more conservative."
        />
        <Slider
          label="Similarity Threshold"
          value={similarityThreshold}
          onChange={v => { setSimilarityThreshold(v); setPreview(null); }}
          min={0.7} max={1.0} step={0.01}
          fmt={v => v.toFixed(2)}
          description="Minimum cosine similarity for a cache hit. Higher = fewer false positives."
        />
        <Slider
          label="Router Confidence Min"
          value={routerConfidenceMin}
          onChange={v => { setRouterConfidenceMin(v); setPreview(null); }}
          min={0.1} max={1.0} step={0.05}
          fmt={v => v.toFixed(2)}
          description="Minimum confidence for adaptive routing decisions. Below this → safe fallback."
        />
      </div>

      {/* Impact preview */}
      <ImpactPreview preview={preview} />

      {/* Actions */}
      <div className="flex items-center gap-3 pt-2">
        <button
          onClick={() => previewMut.mutate()}
          disabled={!dirty || previewMut.isPending}
          className="flex items-center gap-2 px-4 py-2 rounded-xl bg-slate-800 border border-slate-700
            text-sm text-slate-300 hover:bg-slate-700 hover:text-white transition-all
            disabled:opacity-40 disabled:cursor-not-allowed"
        >
          {previewMut.isPending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Eye className="w-4 h-4" />}
          Preview Impact
        </button>

        <button
          onClick={() => applyMut.mutate()}
          disabled={!dirty || applyMut.isPending}
          className="flex items-center gap-2 px-4 py-2 rounded-xl bg-violet-600 hover:bg-violet-500
            text-sm text-white font-medium transition-all
            disabled:opacity-40 disabled:cursor-not-allowed"
        >
          {applyMut.isPending
            ? <Loader2 className="w-4 h-4 animate-spin" />
            : applied ? <CheckCircle className="w-4 h-4 text-emerald-300" /> : <Settings className="w-4 h-4" />
          }
          {applied ? 'Applied!' : 'Apply Changes'}
        </button>

        {applyMut.isError && (
          <span className="text-xs text-red-400">
            {applyMut.error?.response?.data?.detail || 'Apply failed'}
          </span>
        )}
      </div>
    </div>
  );
}
