import React, { useState } from 'react';

interface Props { onNext: () => void; onBack: () => void; onUpdate: (d: any) => void; }

const PROVIDERS = [
  { id: 'openai', name: 'OpenAI', logo: '🟢', placeholder: 'sk-...' },
  { id: 'anthropic', name: 'Anthropic', logo: '🟠', placeholder: 'sk-ant-...' },
  { id: 'gemini', name: 'Google Gemini', logo: '🔵', placeholder: 'AIza...' },
];

export const ProviderKeysStep: React.FC<Props> = ({ onNext, onBack, onUpdate }) => {
  const [keys, setKeys] = useState<Record<string, string>>({});
  const [revealed, setRevealed] = useState<Record<string, boolean>>({});

  const toggleReveal = (id: string) => setRevealed(prev => ({ ...prev, [id]: !prev[id] }));

  const handleNext = () => {
    onUpdate({ providerKeys: keys });
    onNext();
  };

  const hasAtLeastOne = Object.values(keys).some(k => k.trim().length > 10);

  return (
    <div>
      <h2 className="text-2xl font-bold text-white mb-1">Connect AI Providers</h2>
      <p className="text-slate-400 mb-2">Add at least one provider key. Keys are stored encrypted using AES-256.</p>
      <div className="flex items-center gap-1.5 mb-8">
        <span className="text-xs text-emerald-400">🔒 Keys are never logged or exposed after saving.</span>
      </div>

      <div className="space-y-4">
        {PROVIDERS.map(p => (
          <div key={p.id} className="bg-slate-800/60 border border-slate-700/50 rounded-xl p-4">
            <div className="flex items-center gap-3 mb-3">
              <span className="text-2xl">{p.logo}</span>
              <div>
                <p className="text-white font-semibold text-sm">{p.name}</p>
                {keys[p.id]?.length > 10 && (
                  <p className="text-emerald-400 text-xs">✓ Key configured</p>
                )}
              </div>
            </div>
            <div className="relative">
              <input
                type={revealed[p.id] ? 'text' : 'password'}
                value={keys[p.id] || ''}
                onChange={e => setKeys(prev => ({ ...prev, [p.id]: e.target.value }))}
                placeholder={p.placeholder}
                className="w-full px-4 py-2.5 pr-16 bg-slate-900 border border-slate-700 rounded-lg text-white text-sm placeholder-slate-600 focus:outline-none focus:ring-2 focus:ring-blue-500 transition font-mono"
              />
              <button
                onClick={() => toggleReveal(p.id)}
                className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-white text-xs"
              >
                {revealed[p.id] ? 'Hide' : 'Show'}
              </button>
            </div>
          </div>
        ))}
      </div>

      <div className="flex gap-3 mt-8">
        <button onClick={onBack} className="flex-1 py-3.5 bg-slate-800 hover:bg-slate-700 text-slate-300 font-semibold rounded-xl transition">← Back</button>
        <button onClick={handleNext} disabled={!hasAtLeastOne} className="flex-[2] py-3.5 bg-blue-600 hover:bg-blue-500 disabled:opacity-40 disabled:cursor-not-allowed text-white font-semibold rounded-xl transition hover:shadow-lg hover:shadow-blue-500/20">Continue →</button>
      </div>
    </div>
  );
};
