/**
 * pages/intelligence/PromptPilotDashboard.jsx
 * ─────────────────────────────────────────────
 * The Intelligence Dashboard — shows the full pipeline breakdown:
 *   - Live cost guard metrics
 *   - Intent analysis results
 *   - Context budget plan (token allocation per file)
 *   - Model router recommendation
 *   - Compression level selector
 *   - Cumulative savings over session
 */
import { useState, useCallback } from 'react';

/* ─── Mock data for demo (replaced by real API in production) ─── */
const MOCK_PIPELINE = {
  intent: { type: 'REFACTOR', language: 'TypeScript', framework: 'FastAPI', domain: 'Authentication', confidence: 0.92 },
  contextFiles: [
    { path: 'src/auth/AuthService.ts', status: 'FULL', score: 0.94, tokens: 3200, reason: 'Directly imported by active file', confidence: 94 },
    { path: 'src/auth/JwtService.ts', status: 'FULL', score: 0.87, tokens: 1800, reason: 'Exports JwtService referenced in request', confidence: 87 },
    { path: 'src/middleware/AuthMiddleware.ts', status: 'COMPRESSED', score: 0.71, tokens: 820, reason: 'Part of the Authentication domain', confidence: 71 },
    { path: 'src/models/User.ts', status: 'SIGNATURES_ONLY', score: 0.55, tokens: 310, reason: 'Matches entity "user" in path', confidence: 55 },
    { path: 'src/config/database.ts', status: 'SIGNATURES_ONLY', score: 0.42, tokens: 180, reason: 'Recently modified', confidence: 42 },
    { path: 'tests/auth.test.ts', status: 'REFERENCED', score: 0.31, tokens: 50, reason: 'Test file for AuthService', confidence: 31 },
  ],
  cost: {
    original: { tokens: 124000, usd: 1.86, latencyMs: 18600 },
    optimized: { tokens: 6360, usd: 0.09, latencyMs: 955 },
    savings: { tokenPercent: 95, costPercent: 95, latencyMs: 17645 },
    grade: 'A+', qualityConfidence: 91,
  },
  model: { recommended: 'claude-haiku', displayName: 'Claude Haiku 3.5', complexity: 0.47, reasoning: 'Complexity 47% — Haiku handles auth refactors efficiently. Low entity count.', quality: 80 },
  totalRepositoryFiles: 312,
  budget: 8000,
};

const STATUS_META = {
  FULL:            { label: 'Full',        color: '#22c55e', bg: 'rgba(34,197,94,0.10)' },
  COMPRESSED:      { label: 'Compressed',  color: '#f59e0b', bg: 'rgba(245,158,11,0.10)' },
  SIGNATURES_ONLY: { label: 'Signatures',  color: '#f97316', bg: 'rgba(249,115,22,0.10)' },
  REFERENCED:      { label: 'Reference',   color: '#6b7280', bg: 'rgba(107,114,128,0.10)' },
};

const COMPRESSION_MODES = [
  { id: 'ACCURACY', label: 'Maximum Accuracy', desc: 'L0-L1 · 90-100% tokens · Highest quality', icon: '🎯' },
  { id: 'BALANCED', label: 'Balanced', desc: 'L1-L2 · 30-60% tokens · Good quality', icon: '⚖️' },
  { id: 'SAVINGS', label: 'Maximum Savings', desc: 'L2-L4 · 5-20% tokens · Structure only', icon: '💰' },
];

/* ─── Sub-components ─────────────────────────────────────────── */

function GradeBadge({ grade }) {
  const colors = { 'A+': '#22c55e', A: '#84cc16', B: '#f59e0b', C: '#f97316', D: '#ef4444' };
  return (
    <span style={{
      display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
      width: 40, height: 40, borderRadius: '50%',
      background: `${colors[grade] ?? '#6b7280'}20`,
      border: `2px solid ${colors[grade] ?? '#6b7280'}`,
      color: colors[grade] ?? '#6b7280',
      fontWeight: 800, fontSize: 16,
    }}>{grade}</span>
  );
}

function StatCard({ label, value, sub, accent }) {
  return (
    <div style={{
      background: '#161b22', border: '1px solid #30363d', borderRadius: 10, padding: '14px 18px',
      minWidth: 130,
    }}>
      <div style={{ color: '#8b949e', fontSize: 11, textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 4 }}>{label}</div>
      <div style={{ fontSize: 22, fontWeight: 700, color: accent ?? '#e6edf3' }}>{value}</div>
      {sub && <div style={{ color: '#8b949e', fontSize: 11, marginTop: 2 }}>{sub}</div>}
    </div>
  );
}

function IntentBadge({ intent }) {
  return (
    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 16 }}>
      {[
        { label: 'Intent', value: intent.type, color: '#58a6ff' },
        { label: 'Language', value: intent.language, color: '#a78bfa' },
        { label: 'Framework', value: intent.framework, color: '#34d399' },
        { label: 'Domain', value: intent.domain, color: '#fb923c' },
        { label: 'Confidence', value: `${Math.round(intent.confidence * 100)}%`, color: '#22c55e' },
      ].filter((t) => t.value).map((tag) => (
        <span key={tag.label} style={{
          padding: '3px 10px', borderRadius: 20,
          background: '#1f2937', border: '1px solid #30363d',
          fontSize: 12, color: tag.color, fontWeight: 500,
        }}>
          <span style={{ color: '#6b7280' }}>{tag.label}: </span>{tag.value}
        </span>
      ))}
    </div>
  );
}

function ContextFileRow({ file, maxScore }) {
  const meta = STATUS_META[file.status];
  const barWidth = Math.round((file.score / (maxScore || 1)) * 100);
  const shortPath = file.path.split('/').pop();

  return (
    <div style={{
      display: 'grid', gridTemplateColumns: '180px 120px 1fr 70px 70px',
      gap: 12, padding: '10px 14px', borderBottom: '1px solid #1c2128',
      alignItems: 'center', transition: 'background 0.15s',
    }}
    onMouseEnter={(e) => e.currentTarget.style.background = '#161b22'}
    onMouseLeave={(e) => e.currentTarget.style.background = 'transparent'}
    >
      <div title={file.path} style={{ fontFamily: 'monospace', fontSize: 12, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{shortPath}</div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <div style={{ flex: 1, height: 6, background: '#1c2128', borderRadius: 4, overflow: 'hidden' }}>
          <div style={{ width: `${barWidth}%`, height: '100%', background: meta.color, borderRadius: 4, transition: 'width 0.4s' }} />
        </div>
        <span style={{ fontSize: 11, color: '#8b949e', minWidth: 28 }}>{file.confidence}%</span>
      </div>
      <div style={{ fontSize: 11, color: '#8b949e' }}>{file.reason}</div>
      <div style={{
        fontSize: 11, fontWeight: 600, color: meta.color,
        background: meta.bg, padding: '2px 8px', borderRadius: 20, textAlign: 'center',
      }}>{meta.label}</div>
      <div style={{ fontSize: 11, color: '#8b949e', textAlign: 'right' }}>{file.tokens.toLocaleString()}t</div>
    </div>
  );
}

/* ─── Main Dashboard ─────────────────────────────────────────── */

export default function PromptPilotDashboard() {
  const [pipeline] = useState(MOCK_PIPELINE);
  const [compressionMode, setCompressionMode] = useState('BALANCED');
  const [promptText, setPromptText] = useState('');
  const [running, setRunning] = useState(false);

  const maxScore = Math.max(...pipeline.contextFiles.map((f) => f.score), 0.01);
  const totalTokens = pipeline.contextFiles.reduce((s, f) => s + f.tokens, 0);

  const runPipeline = useCallback(async () => {
    if (!promptText.trim()) { return; }
    setRunning(true);
    // In production: call /api/pipeline endpoint
    await new Promise((r) => setTimeout(r, 1200));
    setRunning(false);
  }, [promptText]);

  return (
    <div style={{
      minHeight: '100vh', background: '#0d1117', color: '#e6edf3',
      fontFamily: '-apple-system, "Segoe UI", system-ui, sans-serif',
      padding: '24px 32px', maxWidth: 1200, margin: '0 auto',
    }}>

      {/* ─── Header ─────────────────────────────── */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 28 }}>
        <div>
          <div style={{
            fontSize: 26, fontWeight: 800,
            background: 'linear-gradient(135deg, #58a6ff 0%, #22c55e 100%)',
            WebkitBackgroundClip: 'text', WebkitTextFillColor: 'transparent',
          }}>✦ PromptPilot Intelligence</div>
          <div style={{ color: '#8b949e', fontSize: 14, marginTop: 2 }}>AI Intelligence Layer · Context Budget Planner · Live Cost Guard</div>
        </div>
        <GradeBadge grade={pipeline.cost.grade} />
      </div>

      {/* ─── Prompt input ───────────────────────── */}
      <div style={{
        background: '#161b22', border: '1px solid #30363d', borderRadius: 12,
        padding: 20, marginBottom: 24,
      }}>
        <div style={{ color: '#8b949e', fontSize: 12, fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: 10 }}>
          Your AI Prompt
        </div>
        <textarea
          id="prompt-input"
          value={promptText}
          onChange={(e) => setPromptText(e.target.value)}
          placeholder="e.g. Refactor the authentication service to support OAuth2 refresh tokens"
          style={{
            width: '100%', background: '#0d1117', border: '1px solid #30363d',
            borderRadius: 8, padding: '12px 14px', color: '#e6edf3',
            fontSize: 14, fontFamily: 'inherit', resize: 'vertical', minHeight: 80,
            outline: 'none', boxSizing: 'border-box',
          }}
        />
        <div style={{ display: 'flex', gap: 12, marginTop: 12, alignItems: 'center' }}>
          <button
            id="run-pipeline-btn"
            onClick={runPipeline}
            disabled={!promptText.trim() || running}
            style={{
              background: running ? '#1f2937' : 'linear-gradient(135deg, #1d4ed8, #0ea5e9)',
              color: '#fff', border: 'none', borderRadius: 8, padding: '10px 24px',
              fontSize: 14, fontWeight: 600, cursor: running ? 'not-allowed' : 'pointer',
              display: 'flex', alignItems: 'center', gap: 8,
            }}
          >
            {running ? '⟳ Running pipeline...' : '⚡ Run Pipeline'}
          </button>
          <div style={{ display: 'flex', gap: 8 }}>
            {COMPRESSION_MODES.map((m) => (
              <button
                key={m.id}
                title={m.desc}
                onClick={() => setCompressionMode(m.id)}
                style={{
                  padding: '6px 14px', borderRadius: 20, fontSize: 12, fontWeight: 500,
                  border: `1px solid ${compressionMode === m.id ? '#58a6ff' : '#30363d'}`,
                  background: compressionMode === m.id ? 'rgba(88,166,255,0.10)' : 'transparent',
                  color: compressionMode === m.id ? '#58a6ff' : '#8b949e',
                  cursor: 'pointer',
                }}
              >
                {m.icon} {m.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* ─── Intent Analysis ────────────────────── */}
      <div style={{ marginBottom: 24 }}>
        <SectionTitle>Intent Analysis</SectionTitle>
        <IntentBadge intent={pipeline.intent} />
      </div>

      {/* ─── Stats row ──────────────────────────── */}
      <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', marginBottom: 28 }}>
        <StatCard label="Token Reduction" value={`${pipeline.cost.savings.tokenPercent}%`} sub={`${pipeline.cost.original.tokens.toLocaleString()} → ${pipeline.cost.optimized.tokens.toLocaleString()} tokens`} accent="#22c55e" />
        <StatCard label="Cost Saved" value={`${pipeline.cost.savings.costPercent}%`} sub={`$${pipeline.cost.original.usd.toFixed(2)} → $${pipeline.cost.optimized.usd.toFixed(2)}`} accent="#22c55e" />
        <StatCard label="Latency Saved" value={`${Math.round(pipeline.cost.savings.latencyMs / 1000)}s`} sub="Response time improvement" accent="#f59e0b" />
        <StatCard label="Quality Score" value={`${pipeline.cost.qualityConfidence}%`} sub="Context coverage confidence" accent="#58a6ff" />
        <StatCard label="Context Files" value={pipeline.contextFiles.length} sub={`of ${pipeline.totalRepositoryFiles} indexed`} />
        <StatCard label="Budget Used" value={`${totalTokens.toLocaleString()}`} sub={`of ${pipeline.budget.toLocaleString()} tokens`} />
      </div>

      {/* ─── Context Budget Plan ────────────────── */}
      <div style={{ marginBottom: 28 }}>
        <SectionTitle>Context Budget Plan</SectionTitle>
        <div style={{ background: '#161b22', border: '1px solid #30363d', borderRadius: 12, overflow: 'hidden' }}>
          {/* Header row */}
          <div style={{
            display: 'grid', gridTemplateColumns: '180px 120px 1fr 70px 70px',
            gap: 12, padding: '10px 14px', background: '#0d1117',
            borderBottom: '1px solid #30363d',
            color: '#8b949e', fontSize: 11, fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em',
          }}>
            <div>File</div><div>Relevance</div><div>Why Selected</div><div>Status</div><div style={{ textAlign: 'right' }}>Tokens</div>
          </div>
          {pipeline.contextFiles.map((file) => (
            <ContextFileRow key={file.path} file={file} maxScore={maxScore} />
          ))}
          {/* Budget bar */}
          <div style={{ padding: '12px 14px', borderTop: '1px solid #1c2128' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', color: '#8b949e', fontSize: 11, marginBottom: 6 }}>
              <span>Budget utilization</span>
              <span>{totalTokens.toLocaleString()} / {pipeline.budget.toLocaleString()} tokens</span>
            </div>
            <div style={{ height: 6, background: '#1c2128', borderRadius: 4 }}>
              <div style={{
                height: '100%', borderRadius: 4, background: 'linear-gradient(90deg, #22c55e, #84cc16)',
                width: `${Math.min((totalTokens / pipeline.budget) * 100, 100)}%`,
              }} />
            </div>
          </div>
        </div>
      </div>

      {/* ─── Model Router ────────────────────────── */}
      <div style={{ marginBottom: 28 }}>
        <SectionTitle>Model Router</SectionTitle>
        <div style={{
          background: '#161b22', border: '1px solid #30363d', borderRadius: 12,
          padding: 20, display: 'flex', alignItems: 'flex-start', gap: 20,
        }}>
          <div style={{ flex: 1 }}>
            <div style={{ fontSize: 18, fontWeight: 700, color: '#58a6ff', marginBottom: 4 }}>{pipeline.model.displayName}</div>
            <div style={{ color: '#8b949e', fontSize: 13, marginBottom: 12 }}>{pipeline.model.reasoning}</div>
            <div style={{ display: 'flex', gap: 10 }}>
              <div>
                <div style={{ color: '#8b949e', fontSize: 11, marginBottom: 2 }}>Complexity Score</div>
                <div style={{ fontWeight: 700, fontSize: 20, color: pipeline.model.complexity > 0.6 ? '#f59e0b' : '#22c55e' }}>
                  {Math.round(pipeline.model.complexity * 100)}%
                </div>
              </div>
              <div style={{ width: 1, background: '#30363d', margin: '0 10px' }} />
              <div>
                <div style={{ color: '#8b949e', fontSize: 11, marginBottom: 2 }}>Estimated Quality</div>
                <div style={{ fontWeight: 700, fontSize: 20, color: '#58a6ff' }}>{pipeline.model.quality}%</div>
              </div>
            </div>
          </div>
          <div style={{ minWidth: 160 }}>
            <div style={{ color: '#8b949e', fontSize: 11, marginBottom: 8 }}>Complexity Meter</div>
            <div style={{ height: 8, background: '#1c2128', borderRadius: 4, overflow: 'hidden' }}>
              <div style={{
                height: '100%', borderRadius: 4,
                width: `${Math.round(pipeline.model.complexity * 100)}%`,
                background: pipeline.model.complexity > 0.6
                  ? 'linear-gradient(90deg, #f59e0b, #ef4444)'
                  : 'linear-gradient(90deg, #22c55e, #84cc16)',
              }} />
            </div>
          </div>
        </div>
      </div>

      {/* ─── Compression Levels ──────────────────── */}
      <div>
        <SectionTitle>Compression Levels</SectionTitle>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))', gap: 12 }}>
          {[
            { level: 'L0', name: 'Original', desc: 'Full file text', reduction: '0%', color: '#ef4444' },
            { level: 'L1', name: 'Clean', desc: 'Comments + blank lines removed', reduction: '~25%', color: '#f97316' },
            { level: 'L2', name: 'Signatures', desc: 'Function/class signatures only', reduction: '~65%', color: '#f59e0b' },
            { level: 'L3', name: 'Dependencies', desc: 'Import/export list only', reduction: '~85%', color: '#22c55e' },
            { level: 'L4', name: 'Architecture', desc: 'File path + symbol list', reduction: '~97%', color: '#06b6d4' },
          ].map((l) => (
            <div key={l.level} style={{
              background: '#161b22', border: '1px solid #30363d', borderRadius: 10,
              padding: '12px 16px',
            }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
                <span style={{
                  width: 28, height: 28, borderRadius: 6, display: 'inline-flex', alignItems: 'center',
                  justifyContent: 'center', background: `${l.color}20`, color: l.color,
                  fontSize: 12, fontWeight: 700,
                }}>{l.level}</span>
                <span style={{ fontWeight: 600, fontSize: 14 }}>{l.name}</span>
              </div>
              <div style={{ color: '#8b949e', fontSize: 12, marginBottom: 6 }}>{l.desc}</div>
              <div style={{ color: l.color, fontSize: 13, fontWeight: 600 }}>Token reduction: {l.reduction}</div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function SectionTitle({ children }) {
  return (
    <div style={{
      color: '#8b949e', fontSize: 12, fontWeight: 600,
      textTransform: 'uppercase', letterSpacing: '0.06em',
      marginBottom: 12, display: 'flex', alignItems: 'center', gap: 8,
    }}>
      {children}
      <div style={{ flex: 1, height: 1, background: '#21262d' }} />
    </div>
  );
}
