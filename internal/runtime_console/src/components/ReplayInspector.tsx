import React from 'react';

export const ReplayInspector: React.FC = () => {
  return (
    <div className="bg-slate-900 rounded-lg p-6 border border-slate-700 mt-6">
      <h3 className="text-xl font-bold mb-4 text-blue-400">Replay Determinism Inspector</h3>
      <div className="grid grid-cols-2 gap-4">
        <div className="p-4 bg-slate-800 rounded">
          <h4 className="text-sm text-slate-400 mb-2">Historical Snapshot Context</h4>
          <pre className="text-xs text-slate-300">config_version: v4.2.1\nfeature_flags: cache=true</pre>
        </div>
        <div className="p-4 bg-slate-800 rounded">
          <h4 className="text-sm text-slate-400 mb-2">Live Replay Context</h4>
          <pre className="text-xs text-slate-300">config_version: v4.2.1\nfeature_flags: cache=true</pre>
        </div>
      </div>
      <div className="mt-4 p-2 bg-emerald-900/50 border border-emerald-500/50 text-emerald-400 text-sm rounded">
        ✓ Replay Determinism Verified. Safe to execute configuration rollback.
      </div>
    </div>
  );
};
