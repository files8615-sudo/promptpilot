import React from 'react';

export const SSOManagement: React.FC = () => {
  return (
    <div className="bg-slate-900 border border-slate-700/60 rounded-xl p-6">
      <div className="flex justify-between items-start mb-6">
        <div>
          <h2 className="text-xl font-bold text-white mb-1">Single Sign-On (SSO)</h2>
          <p className="text-slate-400 text-sm">Manage enterprise identity providers for your organization.</p>
        </div>
        <span className="px-3 py-1 bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 text-xs font-bold rounded-full">
          Active: Okta SAML
        </span>
      </div>

      <div className="grid grid-cols-2 gap-4 mb-8">
        <div className="bg-slate-950 border border-blue-500/50 rounded-xl p-5 cursor-pointer hover:bg-slate-900 transition relative overflow-hidden">
          <div className="absolute top-0 left-0 w-1 h-full bg-blue-500" />
          <h3 className="text-white font-semibold mb-1">Okta / SAML 2.0</h3>
          <p className="text-slate-500 text-xs">Currently mapped to 142 users</p>
        </div>
        <div className="bg-slate-950 border border-slate-800 rounded-xl p-5 cursor-pointer hover:border-slate-600 transition">
          <h3 className="text-slate-300 font-semibold mb-1">Entra ID (Azure AD)</h3>
          <p className="text-slate-500 text-xs">Not configured</p>
        </div>
      </div>

      <div className="space-y-4">
        <h4 className="text-sm font-semibold text-white uppercase tracking-wider">Okta Configuration</h4>
        <div>
          <label className="block text-sm font-medium text-slate-300 mb-1">IdP Entity ID</label>
          <input value="https://acme.okta.com/app/exk123abc/sso/saml" readOnly className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-400 font-mono text-sm" />
        </div>
        <div>
          <label className="block text-sm font-medium text-slate-300 mb-1">SSO URL</label>
          <input value="https://acme.okta.com/app/exk123abc/sso/saml" readOnly className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-400 font-mono text-sm" />
        </div>
        <div className="flex gap-3 pt-2">
          <button className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-white text-sm font-semibold rounded-lg transition">Rotate Certificate</button>
          <button className="px-4 py-2 bg-red-500/10 hover:bg-red-500/20 text-red-400 text-sm font-semibold rounded-lg transition">Disable SSO</button>
        </div>
      </div>
    </div>
  );
};
