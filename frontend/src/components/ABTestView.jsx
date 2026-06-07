import React, { useState, useEffect } from 'react';
import { Beaker, TrendingUp, Award, Clock, RotateCcw, CheckCircle2, AlertCircle, Plus } from 'lucide-react';
import { API_BASE_URL } from '../config';

const ABTestView = ({ darkMode, isAuthenticated, getAuthHeaders, onRequireLogin }) => {
  const [experiments, setExperiments] = useState([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState(null);
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [isCreating, setIsCreating] = useState(false);
  const [createError, setCreateError] = useState('');
  const [newLab, setNewLab] = useState({
    name: '',
    variantA: '',
    variantB: ''
  });

  useEffect(() => {
    if (isAuthenticated) {
      fetchExperiments();
    } else {
      setIsLoading(false);
    }
  }, [isAuthenticated]);

  const fetchExperiments = async () => {
    try {
      setIsLoading(true);
      // Fetch experiments from backend (assuming endpoint exists or we'll add one)
      const response = await fetch(`${API_BASE_URL}/ab-tests/user`, {
        headers: getAuthHeaders()
      });
      if (!response.ok) throw new Error('Failed to fetch experiments');
      const data = await response.json();
      setExperiments(data);
    } catch (err) {
      setError(err.message);
    } finally {
      setIsLoading(false);
    }
  };

  const handleComplete = async (id) => {
    try {
      const response = await fetch(`${API_BASE_URL}/ab-tests/${id}/complete`, {
        method: 'POST',
        headers: getAuthHeaders()
      });
      if (!response.ok) throw new Error('Failed to complete experiment');
      await fetchExperiments();
    } catch (err) {
      console.error(err);
    }
  };

  const resetCreateForm = () => {
    setNewLab({
      name: '',
      variantA: '',
      variantB: ''
    });
    setCreateError('');
  };

  const handleCreateExperiment = async () => {
    const name = newLab.name.trim();
    const variantA = newLab.variantA.trim();
    const variantB = newLab.variantB.trim();

    if (!name || !variantA || !variantB) {
      setCreateError('Please fill lab name and both variant prompts.');
      return;
    }

    try {
      setIsCreating(true);
      setCreateError('');

      const payload = {
        name,
        variants: [
          { name: 'Variant A', prompt: variantA },
          { name: 'Variant B', prompt: variantB }
        ]
      };

      const response = await fetch(`${API_BASE_URL}/ab-tests`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...getAuthHeaders()
        },
        body: JSON.stringify(payload)
      });

      if (!response.ok) {
        throw new Error('Failed to create A/B experiment');
      }

      resetCreateForm();
      setShowCreateForm(false);
      await fetchExperiments();
    } catch (err) {
      setCreateError(err.message || 'Failed to create experiment');
    } finally {
      setIsCreating(false);
    }
  };

  if (!isAuthenticated) {
    return (
      <div className="flex flex-col items-center justify-center p-12 text-center">
        <div className="rounded-full bg-indigo-100 p-4 mb-6">
          <Beaker className="h-10 w-10 text-indigo-600" />
        </div>
        <h2 className={`text-2xl font-bold mb-2 ${darkMode ? 'text-white' : 'text-slate-900'}`}>Advanced A/B Testing</h2>
        <p className={`max-w-md mb-8 ${darkMode ? 'text-slate-400' : 'text-slate-600'}`}>
          Compare multiple prompt variants, track performance metrics, and let AI determine the winner with statistical significance.
        </p>
        <button
          onClick={onRequireLogin}
          className="px-8 py-3 bg-indigo-600 hover:bg-indigo-700 text-white font-bold rounded-2xl shadow-lg transition-all transform hover:scale-105"
        >
          Sign In to Access A/B Labs
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-8 transition-all duration-300">
      <div className="flex items-center justify-between">
        <div>
          <h2 className={`text-2xl font-bold ${darkMode ? 'text-white' : 'text-slate-900'}`}>Experimental Labs</h2>
          <p className={`text-sm ${darkMode ? 'text-slate-400' : 'text-slate-600'}`}>Manage and analyze your prompt performance experiments.</p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => {
              setShowCreateForm(prev => !prev);
              if (showCreateForm) {
                resetCreateForm();
              }
            }}
            className="inline-flex items-center gap-2 px-3 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-semibold transition-all duration-200 hover:scale-[1.02] active:scale-[0.98]"
          >
            <Plus className="h-4 w-4" />
            New Lab
          </button>
          <button
            onClick={fetchExperiments}
            className={`p-2 rounded-xl border transition-all duration-200 hover:scale-[1.02] active:scale-[0.98] ${darkMode ? 'border-slate-700 bg-slate-800 hover:bg-slate-700 text-white' : 'border-slate-200 bg-white hover:bg-slate-50 text-slate-700'}`}
          >
            <RotateCcw className={`h-5 w-5 ${isLoading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {showCreateForm && (
        <div className={`rounded-2xl border p-5 space-y-4 transition-all duration-300 ${darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'} ${showCreateForm ? 'opacity-100 translate-y-0' : 'opacity-0 -translate-y-1'}`}>
          <h3 className={`text-lg font-bold ${darkMode ? 'text-white' : 'text-slate-900'}`}>Create New A/B Lab</h3>

          <div className="grid gap-4 md:grid-cols-2">
            <input
              value={newLab.name}
              onChange={(e) => setNewLab(prev => ({ ...prev, name: e.target.value }))}
              placeholder="Lab name (e.g. Email Subject Test)"
              className={`w-full rounded-xl border px-3 py-2 text-sm outline-none ${darkMode ? 'border-slate-600 bg-slate-700 text-white placeholder:text-slate-400' : 'border-slate-200 bg-white text-slate-900 placeholder:text-slate-400'}`}
            />
            <div className={`text-xs self-center ${darkMode ? 'text-slate-400' : 'text-slate-600'}`}>
              Add two prompt variants to compare performance.
            </div>
          </div>

          <div className="grid gap-4 md:grid-cols-2">
            <textarea
              value={newLab.variantA}
              onChange={(e) => setNewLab(prev => ({ ...prev, variantA: e.target.value }))}
              placeholder="Variant A prompt"
              rows={4}
              className={`w-full rounded-xl border px-3 py-2 text-sm outline-none resize-none ${darkMode ? 'border-slate-600 bg-slate-700 text-white placeholder:text-slate-400' : 'border-slate-200 bg-white text-slate-900 placeholder:text-slate-400'}`}
            />
            <textarea
              value={newLab.variantB}
              onChange={(e) => setNewLab(prev => ({ ...prev, variantB: e.target.value }))}
              placeholder="Variant B prompt"
              rows={4}
              className={`w-full rounded-xl border px-3 py-2 text-sm outline-none resize-none ${darkMode ? 'border-slate-600 bg-slate-700 text-white placeholder:text-slate-400' : 'border-slate-200 bg-white text-slate-900 placeholder:text-slate-400'}`}
            />
          </div>

          {createError && (
            <p className="text-sm text-red-500">{createError}</p>
          )}

          <div className="flex items-center gap-3">
            <button
              onClick={handleCreateExperiment}
              disabled={isCreating}
            className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-semibold disabled:opacity-60 transition-all duration-200 hover:scale-[1.02] active:scale-[0.98]"
            >
              {isCreating ? 'Creating...' : 'Create Lab'}
            </button>
            <button
              onClick={() => {
                setShowCreateForm(false);
                resetCreateForm();
              }}
              className={`px-4 py-2 rounded-xl text-sm font-semibold border transition-all duration-200 hover:scale-[1.02] active:scale-[0.98] ${darkMode ? 'border-slate-600 text-slate-200 hover:bg-slate-700' : 'border-slate-300 text-slate-700 hover:bg-slate-100'}`}
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {isLoading ? (
        <div className="grid gap-6 md:grid-cols-2 lg:grid-cols-3">
          {[1, 2, 3].map(i => (
            <div key={i} className={`h-64 rounded-3xl animate-pulse ${darkMode ? 'bg-slate-800' : 'bg-slate-100'}`}></div>
          ))}
        </div>
      ) : experiments.length > 0 ? (
        <div className="grid gap-6 md:grid-cols-2 lg:grid-cols-3">
          {experiments.map((exp) => (
            <div key={exp.id} className={`rounded-3xl border p-6 shadow-sm flex flex-col transition-all duration-300 hover:-translate-y-1 hover:shadow-md ${darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'}`}>
              <div className="flex justify-between items-start mb-4">
                <h3 className={`font-bold text-lg ${darkMode ? 'text-white' : 'text-slate-900'}`}>{exp.name}</h3>
                <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${
                  exp.status === 'running' ? 'bg-amber-100 text-amber-700' : 'bg-emerald-100 text-emerald-700'
                }`}>
                  {exp.status.toUpperCase()}
                </span>
              </div>

              <div className="space-y-4 flex-1">
                <div className="grid grid-cols-2 gap-3">
                  <div className={`p-3 rounded-2xl ${darkMode ? 'bg-slate-700' : 'bg-slate-50'}`}>
                    <div className="flex items-center gap-2 mb-1 text-slate-500">
                      <TrendingUp className="h-3 w-3" />
                      <span className="text-[10px] uppercase font-bold">Avg Score</span>
                    </div>
                    <p className={`text-lg font-black ${darkMode ? 'text-white' : 'text-slate-900'}`}>
                      {exp.avg_score?.toFixed(1) || '—'}
                    </p>
                  </div>
                  <div className={`p-3 rounded-2xl ${darkMode ? 'bg-slate-700' : 'bg-slate-50'}`}>
                    <div className="flex items-center gap-2 mb-1 text-slate-500">
                      <Award className="h-3 w-3" />
                      <span className="text-[10px] uppercase font-bold">Winner</span>
                    </div>
                    <p className={`text-xs font-bold truncate ${darkMode ? 'text-indigo-300' : 'text-indigo-600'}`}>
                      {exp.winner_variant || 'Sampling...'}
                    </p>
                  </div>
                </div>
                {Array.isArray(exp.variants_ranked) && exp.variants_ranked.length > 0 && (
                  <div className={`rounded-2xl p-3 ${darkMode ? 'bg-slate-700' : 'bg-slate-50'}`}>
                    <p className="text-[10px] uppercase font-bold text-slate-500 mb-2">Top 3 ranked variants</p>
                    <div className="space-y-1">
                      {exp.variants_ranked.slice(0, 3).map((item) => (
                        <p key={`${exp.id}-${item.rank}-${item.name}`} className={`text-xs ${darkMode ? 'text-slate-200' : 'text-slate-700'}`}>
                          #{item.rank} {item.name} - {item.weighted_score}
                        </p>
                      ))}
                    </div>
                  </div>
                )}

                <div className="flex items-center gap-3 text-xs text-slate-500">
                  <Clock className="h-3 w-3" />
                  <span>Started {new Date(exp.created_at).toLocaleDateString()}</span>
                </div>
              </div>

              <div className="mt-6 pt-4 border-t border-slate-100 dark:border-slate-700">
                {exp.status === 'running' ? (
                  <button
                    onClick={() => handleComplete(exp.id)}
                    className="w-full py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-xl text-sm font-bold shadow-md transition-all duration-200 hover:scale-[1.01] active:scale-[0.99]"
                  >
                    Complete & Analyze
                  </button>
                ) : (
                  <div className="flex items-center gap-2 text-emerald-600 font-bold text-sm">
                    <CheckCircle2 className="h-4 w-4" />
                    Winner Selected
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className={`rounded-3xl border p-12 text-center transition-all duration-300 hover:shadow-md ${darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'}`}>
          <AlertCircle className="h-12 w-12 text-slate-400 mx-auto mb-4" />
          <h3 className={`text-xl font-bold mb-2 ${darkMode ? 'text-white' : 'text-slate-900'}`}>No Active Experiments</h3>
          <p className={`text-sm mb-6 ${darkMode ? 'text-slate-400' : 'text-slate-600'}`}>
            Ready to optimize? Enable A/B Testing when running a new prompt analysis to start your first lab.
          </p>
          <button
            onClick={() => setShowCreateForm(true)}
            className="px-6 py-2 border-2 border-indigo-600 text-indigo-600 font-bold rounded-xl hover:bg-indigo-50 transition-all duration-200 hover:scale-[1.02] active:scale-[0.98]"
          >
            Start New Lab
          </button>
        </div>
      )}
    </div>
  );
};

export default ABTestView;
