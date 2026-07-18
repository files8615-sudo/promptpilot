import React, { useEffect, useState } from 'react';
import { Key, Eye, EyeOff, Copy, Trash2, Plus, AlertCircle, CheckCircle, RefreshCw, ExternalLink, ShieldCheck } from 'lucide-react';
import api from '../api';

const PROVIDER_INFO = {
  openai: {
    name: 'OpenAI',
    placeholder: 'sk-proj-...',
    docs: 'https://platform.openai.com/api-keys',
    color: 'emerald',
  },
  anthropic: {
    name: 'Anthropic (Claude)',
    placeholder: 'sk-ant-api03-...',
    docs: 'https://console.anthropic.com/settings/keys',
    color: 'amber',
  },
  gemini: {
    name: 'Google Gemini',
    placeholder: 'AIzaSy...',
    docs: 'https://aistudio.google.com/app/apikey',
    color: 'blue',
  },
  groq: {
    name: 'Groq',
    placeholder: 'gsk_...',
    docs: 'https://console.groq.com/keys',
    color: 'orange',
  },
};

const ByokManager = ({ darkMode }) => {
  const [loading, setLoading] = useState(false);
  const [platformKey, setPlatformKey] = useState('');
  const [showPlatformKey, setShowPlatformKey] = useState(false);
  const [byokKeys, setByokKeys] = useState({});
  const [copiedKey, setCopiedKey] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  // Active form state per provider
  const [editingProvider, setEditingProvider] = useState(null);
  const [newKeyInput, setNewKeyInput] = useState('');

  const fetchKeys = async () => {
    setLoading(true);
    setError('');
    try {
      const response = await api.get('/api/v1/keys');
      setPlatformKey(response.data.platform_api_key || '');
      
      const keyMap = {};
      (response.data.byok_keys || []).forEach((k) => {
        keyMap[k.provider_id] = k.key_preview;
      });
      setByokKeys(keyMap);
    } catch (err) {
      console.error('Failed to fetch keys:', err);
      setError('Failed to load API keys. Please try refreshing.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchKeys();
  }, []);

  const handleCopyPlatformKey = () => {
    if (!platformKey) return;
    navigator.clipboard.writeText(platformKey);
    setCopiedKey(true);
    setTimeout(() => setCopiedKey(false), 2000);
  };

  const handleSaveKey = async (providerId) => {
    if (!newKeyInput.trim()) return;
    setLoading(true);
    setError('');
    setSuccess('');
    try {
      await api.post('/api/v1/keys', {
        provider_id: providerId,
        api_key: newKeyInput.trim(),
      });
      setSuccess(`Successfully updated ${PROVIDER_INFO[providerId]?.name || providerId} key.`);
      setNewKeyInput('');
      setEditingProvider(null);
      await fetchKeys();
    } catch (err) {
      console.error('Failed to save key:', err);
      setError(err.message || 'Failed to save key.');
    } finally {
      setLoading(false);
    }
  };

  const handleDeleteKey = async (providerId) => {
    const provName = PROVIDER_INFO[providerId]?.name || providerId;
    if (!window.confirm(`Are you sure you want to delete your configured key for ${provName}?`)) {
      return;
    }
    setLoading(true);
    setError('');
    setSuccess('');
    try {
      await api.delete(`/api/v1/keys/${providerId}`);
      setSuccess(`Deleted ${provName} API key.`);
      await fetchKeys();
    } catch (err) {
      console.error('Failed to delete key:', err);
      setError(err.message || 'Failed to delete key.');
    } finally {
      setLoading(false);
    }
  };

  const themeBorder = darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white';
  const themeTextMuted = darkMode ? 'text-slate-400' : 'text-slate-500';
  const themeText = darkMode ? 'text-white' : 'text-slate-900';

  return (
    <div className={`mx-auto max-w-4xl px-4 py-8 transition-all duration-300 ${themeText}`}>
      <div className="mb-8">
        <h2 className="text-3xl font-extrabold tracking-tight">API Key Management</h2>
        <p className={`mt-2 text-sm ${themeTextMuted}`}>
          Configure your platform developer credentials and securely store your own keys for BYOK routing.
        </p>
      </div>

      {error && (
        <div className="mb-6 flex items-center gap-3 rounded-lg border border-red-200 bg-red-50 p-4 text-red-800 dark:border-red-900/30 dark:bg-red-950/20 dark:text-red-300">
          <AlertCircle className="h-5 w-5 flex-shrink-0 text-red-600 dark:text-red-400" />
          <p className="text-sm font-semibold">{error}</p>
        </div>
      )}

      {success && (
        <div className="mb-6 flex items-center gap-3 rounded-lg border border-green-200 bg-green-50 p-4 text-green-800 dark:border-green-900/30 dark:bg-green-950/20 dark:text-green-300">
          <CheckCircle className="h-5 w-5 flex-shrink-0 text-green-600 dark:text-green-400" />
          <p className="text-sm font-semibold">{success}</p>
        </div>
      )}

      {/* Developer API Key Section */}
      <div className={`mb-10 rounded-lg border p-6 shadow-sm ${themeBorder}`}>
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className={`flex h-10 w-10 items-center justify-center rounded-lg ${darkMode ? 'bg-slate-700' : 'bg-slate-100'}`}>
              <Key className="h-5 w-5 text-indigo-500" />
            </div>
            <div>
              <h3 className="text-lg font-bold">Platform Developer Key</h3>
              <p className={`text-xs ${themeTextMuted}`}>Use this key to authorize requests from CLI, IDE plugins, or SDKs.</p>
            </div>
          </div>
          <button
            onClick={fetchKeys}
            disabled={loading}
            className={`rounded-lg p-2 transition ${darkMode ? 'hover:bg-slate-700' : 'hover:bg-slate-100'}`}
            title="Refresh keys"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>

        <div className="mt-6 flex flex-col gap-3 sm:flex-row">
          <div className="relative flex-1">
            <input
              type={showPlatformKey ? 'text' : 'password'}
              readOnly
              value={platformKey}
              className={`w-full rounded-lg border px-4 py-3 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-indigo-500 ${
                darkMode ? 'border-slate-700 bg-slate-900 text-slate-100' : 'border-slate-300 bg-slate-50 text-slate-800'
              }`}
            />
            <button
              onClick={() => setShowPlatformKey(!showPlatformKey)}
              className="absolute right-3 top-3.5 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
            >
              {showPlatformKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
            </button>
          </div>
          <button
            onClick={handleCopyPlatformKey}
            className="flex items-center justify-center gap-2 rounded-lg bg-indigo-600 px-5 py-3 text-sm font-bold text-white hover:bg-indigo-700 transition"
          >
            {copiedKey ? (
              <>
                <CheckCircle className="h-4 w-4" /> Copied!
              </>
            ) : (
              <>
                <Copy className="h-4 w-4" /> Copy Key
              </>
            )}
          </button>
        </div>
      </div>

      {/* BYOK Section */}
      <div>
        <div className="mb-6">
          <h3 className="text-xl font-bold">Bring Your Own Key (BYOK)</h3>
          <p className={`text-xs ${themeTextMuted}`}>
            Securely save your keys using tenant envelope encryption. Configured keys bypass platform credit gates.
          </p>
        </div>

        <div className="grid gap-4 sm:grid-cols-2">
          {Object.entries(PROVIDER_INFO).map(([id, info]) => {
            const preview = byokKeys[id];
            const isConfigured = !!preview;
            const isEditing = editingProvider === id;

            return (
              <div
                key={id}
                className={`flex flex-col justify-between rounded-lg border p-5 transition ${themeBorder}`}
              >
                <div>
                  <div className="flex items-start justify-between">
                    <div>
                      <h4 className="font-bold">{info.name}</h4>
                      <a
                        href={info.docs}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 mt-1 text-xs text-indigo-500 hover:underline"
                      >
                        Get Key <ExternalLink className="h-3 w-3" />
                      </a>
                    </div>
                    {isConfigured ? (
                      <span className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-medium border bg-emerald-500/10 border-emerald-500/20 text-emerald-500 dark:text-emerald-400`}>
                        <ShieldCheck className="h-3 w-3" /> Configured
                      </span>
                    ) : (
                      <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-500 border border-slate-200 dark:bg-slate-900 dark:border-slate-800 dark:text-slate-400">
                        Not Configured
                      </span>
                    )}
                  </div>

                  {isConfigured && !isEditing && (
                    <div className="mt-4">
                      <span className={`rounded font-mono text-xs px-2 py-1 ${darkMode ? 'bg-slate-900 text-slate-400' : 'bg-slate-100 text-slate-600'}`}>
                        {preview}
                      </span>
                    </div>
                  )}

                  {isEditing && (
                    <div className="mt-4">
                      <label className={`block text-xs font-bold uppercase ${themeTextMuted}`}>API Key</label>
                      <input
                        type="password"
                        placeholder={info.placeholder}
                        value={newKeyInput}
                        onChange={(e) => setNewKeyInput(e.target.value)}
                        className={`mt-1.5 w-full rounded border px-3 py-2 text-xs font-mono focus:outline-none focus:ring-1 focus:ring-indigo-500 ${
                          darkMode ? 'border-slate-700 bg-slate-900 text-slate-100' : 'border-slate-300 bg-white text-slate-800'
                        }`}
                      />
                      <div className="mt-3 flex gap-2">
                        <button
                          onClick={() => handleSaveKey(id)}
                          disabled={loading || !newKeyInput}
                          className="rounded bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 transition"
                        >
                          Save Key
                        </button>
                        <button
                          onClick={() => {
                            setEditingProvider(null);
                            setNewKeyInput('');
                          }}
                          className={`rounded px-3 py-1.5 text-xs font-semibold border transition ${
                            darkMode ? 'border-slate-700 text-slate-300 hover:bg-slate-700' : 'border-slate-300 text-slate-600 hover:bg-slate-100'
                          }`}
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  )}
                </div>

                {!isEditing && (
                  <div className="mt-6 flex gap-2">
                    <button
                      onClick={() => {
                        setEditingProvider(id);
                        setNewKeyInput('');
                      }}
                      className={`flex flex-1 items-center justify-center gap-1.5 rounded-lg border py-2 text-xs font-bold transition ${
                        darkMode
                          ? 'border-slate-700 hover:bg-slate-700 text-white'
                          : 'border-slate-200 hover:bg-slate-100 text-slate-800'
                      }`}
                    >
                      <Plus className="h-3.5 w-3.5" />
                      {isConfigured ? 'Update' : 'Configure'}
                    </button>
                    {isConfigured && (
                      <button
                        onClick={() => handleDeleteKey(id)}
                        disabled={loading}
                        className="rounded-lg border border-red-500/20 bg-red-500/10 p-2 text-red-500 hover:bg-red-500/20 transition"
                        title="Delete key"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};

export default ByokManager;
