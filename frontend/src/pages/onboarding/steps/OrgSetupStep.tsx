import React, { useState } from 'react';

interface Props { onNext: () => void; onUpdate: (d: any) => void; }

export const OrgSetupStep: React.FC<Props> = ({ onNext, onUpdate }) => {
  const [name, setName] = useState('');
  const [slug, setSlug] = useState('');
  const [region, setRegion] = useState('us-east-1');

  const handleNext = () => {
    onUpdate({ orgName: name, orgSlug: slug, region });
    onNext();
  };

  return (
    <div>
      <h2 className="text-2xl font-bold text-white mb-1">Set Up Your Organization</h2>
      <p className="text-slate-400 mb-8">This defines your enterprise workspace and data residency region.</p>

      <div className="space-y-5">
        <div>
          <label className="block text-sm font-medium text-slate-300 mb-2">Organization Name</label>
          <input
            value={name}
            onChange={e => setName(e.target.value)}
            placeholder="Acme Corporation"
            className="w-full px-4 py-3 bg-slate-800 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent transition"
          />
        </div>
        <div>
          <label className="block text-sm font-medium text-slate-300 mb-2">Workspace Slug</label>
          <div className="flex items-center">
            <span className="px-3 py-3 bg-slate-800/50 border border-r-0 border-slate-700 rounded-l-xl text-slate-500 text-sm">acme.orchestrator.ai/</span>
            <input
              value={slug}
              onChange={e => setSlug(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ''))}
              placeholder="acme-corp"
              className="flex-1 px-4 py-3 bg-slate-800 border border-slate-700 rounded-r-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500 transition"
            />
          </div>
        </div>
        <div>
          <label className="block text-sm font-medium text-slate-300 mb-2">Data Residency Region</label>
          <select
            value={region}
            onChange={e => setRegion(e.target.value)}
            className="w-full px-4 py-3 bg-slate-800 border border-slate-700 rounded-xl text-white focus:outline-none focus:ring-2 focus:ring-blue-500 transition"
          >
            <option value="us-east-1">🇺🇸 US East (Virginia)</option>
            <option value="eu-central-1">🇪🇺 EU Central (Frankfurt) — GDPR</option>
            <option value="ap-northeast-1">🇯🇵 Asia Pacific (Tokyo)</option>
          </select>
        </div>
      </div>

      <button
        onClick={handleNext}
        disabled={!name || !slug}
        className="w-full mt-8 py-3.5 bg-blue-600 hover:bg-blue-500 disabled:opacity-40 disabled:cursor-not-allowed text-white font-semibold rounded-xl transition-all duration-200 hover:shadow-lg hover:shadow-blue-500/20"
      >
        Continue →
      </button>
    </div>
  );
};
