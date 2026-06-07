import React, { useMemo } from 'react';

const NODE_W = 140;
const NODE_H = 52;
const COL_GAP = 200;
const ROW_GAP = 80;

const TIER_COLOR = {
  cheap: { bg: '#064e3b', border: '#34d399', text: '#6ee7b7' },
  mid:   { bg: '#1e3a5f', border: '#60a5fa', text: '#93c5fd' },
  high:  { bg: '#4a1d4a', border: '#e879f9', text: '#f0abfc' },
};

function ModelNode({ model, active, onClick }) {
  const tier = model.tier || 'mid';
  const col = TIER_COLOR[tier] || TIER_COLOR.mid;
  const weight = Math.round((model.weight || 0) * 100);
  const health = model.health_score ?? model.success_rate ?? null;

  return (
    <g onClick={() => onClick?.(model)} style={{ cursor: 'pointer' }}>
      <rect
        x={0} y={0} width={NODE_W} height={NODE_H} rx={10}
        fill={col.bg}
        stroke={active ? '#fff' : col.border}
        strokeWidth={active ? 2 : 1}
        style={{ transition: 'all 0.2s' }}
      />
      <text x={NODE_W / 2} y={18} textAnchor="middle" fontSize={11} fill={col.text} fontWeight={600}>
        {model.name || model.model_id}
      </text>
      <text x={NODE_W / 2} y={33} textAnchor="middle" fontSize={10} fill="#94a3b8">
        {weight}% weight
      </text>
      {health !== null && (
        <text x={NODE_W / 2} y={46} textAnchor="middle" fontSize={9} fill={health >= 0.8 ? '#34d399' : health >= 0.5 ? '#fbbf24' : '#f87171'}>
          health: {(health * 100).toFixed(0)}%
        </text>
      )}
    </g>
  );
}

function Edge({ x1, y1, x2, y2, weight = 0, animated }) {
  const opacity = 0.2 + weight * 0.7;
  const sw = 1 + weight * 2;
  const cx = (x1 + x2) / 2;
  const d = `M ${x1} ${y1} C ${cx} ${y1}, ${cx} ${y2}, ${x2} ${y2}`;
  return (
    <path
      d={d}
      fill="none"
      stroke="#60a5fa"
      strokeWidth={sw}
      strokeOpacity={opacity}
      strokeDasharray={animated ? '8 4' : undefined}
    >
      {animated && (
        <animate attributeName="stroke-dashoffset" from="12" to="0" dur="1s" repeatCount="indefinite" />
      )}
    </path>
  );
}

export function RoutingVisualization({ routingData, onModelClick }) {
  const models = routingData?.models || routingData?.model_weights || [];
  const totalRequests = routingData?.total_requests ?? 0;
  const mode = routingData?.mode || 'adaptive';

  // Group models by tier
  const grouped = useMemo(() => {
    const g = { cheap: [], mid: [], high: [] };
    for (const m of models) {
      const tier = m.tier || 'mid';
      if (g[tier]) g[tier].push(m);
      else g.mid.push(m);
    }
    return Object.entries(g).filter(([, v]) => v.length > 0);
  }, [models]);

  if (!models.length) {
    return (
      <div className="bg-slate-900 border border-slate-700/50 rounded-2xl p-6 flex items-center justify-center h-48">
        <p className="text-slate-500 text-sm">No routing data available</p>
      </div>
    );
  }

  // Layout: entry node → tier columns → models
  const svgW = 80 + grouped.length * (NODE_W + COL_GAP);
  const maxPerCol = Math.max(...grouped.map(([, v]) => v.length));
  const svgH = Math.max(200, maxPerCol * ROW_GAP + 80);

  // Entry node center
  const entryX = 20;
  const entryY = svgH / 2;

  // Tier column x positions
  const tierXs = grouped.map((_, ci) => 100 + ci * (NODE_W + COL_GAP));

  // Model positions
  const modelPositions = grouped.flatMap(([tier, tModels], ci) => {
    const x = tierXs[ci];
    const totalH = tModels.length * NODE_H + (tModels.length - 1) * (ROW_GAP - NODE_H);
    const startY = (svgH - totalH) / 2;
    return tModels.map((m, ri) => ({
      model: m,
      tier,
      x,
      y: startY + ri * ROW_GAP,
    }));
  });

  return (
    <div className="bg-slate-900 border border-slate-700/50 rounded-2xl p-5 space-y-3">
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-sm font-semibold text-white">Routing Visualization</h3>
          <p className="text-xs text-slate-500">Live model weight distribution — mode: <span className="text-violet-300">{mode}</span></p>
        </div>
        <div className="text-right">
          <div className="text-lg font-bold text-white">{totalRequests.toLocaleString()}</div>
          <div className="text-xs text-slate-500">total requests</div>
        </div>
      </div>

      <div className="overflow-x-auto">
        <svg width={svgW} height={svgH} style={{ minWidth: svgW }}>
          {/* Entry node */}
          <rect x={entryX} y={entryY - 20} width={60} height={40} rx={8}
            fill="#1e293b" stroke="#475569" strokeWidth={1.5} />
          <text x={entryX + 30} y={entryY - 5} textAnchor="middle" fontSize={10} fill="#94a3b8" fontWeight={600}>Router</text>
          <text x={entryX + 30} y={entryY + 9} textAnchor="middle" fontSize={9} fill="#64748b">{mode}</text>

          {/* Edges */}
          {modelPositions.map(({ model, x, y }, i) => (
            <Edge
              key={i}
              x1={entryX + 60}
              y1={entryY}
              x2={x}
              y2={y + NODE_H / 2}
              weight={model.weight || 0}
              animated={model.active}
            />
          ))}

          {/* Model nodes */}
          {modelPositions.map(({ model, x, y }, i) => (
            <g key={i} transform={`translate(${x}, ${y})`}>
              <ModelNode model={model} active={model.active} onClick={onModelClick} />
            </g>
          ))}

          {/* Tier labels */}
          {grouped.map(([tier], ci) => (
            <text
              key={ci}
              x={tierXs[ci] + NODE_W / 2}
              y={16}
              textAnchor="middle"
              fontSize={10}
              fill="#64748b"
              letterSpacing={1}
            >
              {tier.toUpperCase()} TIER
            </text>
          ))}
        </svg>
      </div>

      {/* Legend */}
      <div className="flex gap-4 text-xs text-slate-500 flex-wrap pt-1">
        {Object.entries(TIER_COLOR).map(([t, c]) => (
          <span key={t} className="flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full inline-block" style={{ backgroundColor: c.border }} />
            {t} tier
          </span>
        ))}
        <span className="ml-auto">Edge width ∝ routing weight</span>
      </div>
    </div>
  );
}
