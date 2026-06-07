import React from 'react';

export const ConfigDiffViewer: React.FC<{ diff: any }> = ({ diff }) => {
  return (
    <div className="bg-slate-900 rounded-lg p-6 border border-slate-700">
      <h3 className="text-xl font-bold mb-4 text-emerald-400">Configuration Diff Review</h3>
      <div className="grid grid-cols-2 gap-4 text-sm font-mono">
        <div>
          <h4 className="text-slate-400 mb-2">Current Active</h4>
          <pre className="text-red-400 overflow-x-auto">{JSON.stringify(diff?.current || {}, null, 2)}</pre>
        </div>
        <div>
          <h4 className="text-slate-400 mb-2">Proposed Revision</h4>
          <pre className="text-emerald-400 overflow-x-auto">{JSON.stringify(diff?.proposed || {}, null, 2)}</pre>
        </div>
      </div>
      <div className="mt-6 flex gap-4">
        <button className="px-4 py-2 bg-emerald-600 rounded text-white font-bold hover:bg-emerald-500">Approve & Sign</button>
        <button className="px-4 py-2 bg-red-600 rounded text-white font-bold hover:bg-red-500">Reject</button>
      </div>
    </div>
  );
};
