import { useState, useEffect } from 'react'
import { Send, ChevronDown, MessageSquare, Settings } from 'lucide-react'

function PromptForm({ onSubmit, isLoading, initialPrompt = '', darkMode = false, previewMode = false, onRequireLogin }) {
  const defaultFormData = {
    raw_prompt: '',
    audience: '',
    output_format: '',
    tone: '',
    domain: '',
    chatbot_name: 'AI Mentor',
    constraints: '',
    context_notes: '',
    model_provider: 'openai',
    model_name: 'gpt-4',
    compare_models: 'openai,gemini'
  }

  const [formData, setFormData] = useState(defaultFormData)

  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [enableOptimization, setEnableOptimization] = useState(false)
  const [enableABTest, setEnableABTest] = useState(false)

  // ✅ FIX: define refinementSteps
  const [refinementSteps, setRefinementSteps] = useState([
    'Understand the goal',
    'Add constraints',
    'Refine output'
  ])

  // ✅ FIX: define promptSuggestions
  const promptSuggestions = [
    'Be specific about your goal',
    'Mention target audience',
    'Define output format',
    'Add constraints if needed'
  ]

  const readinessChecks = [
    { label: 'Goal provided', done: formData.raw_prompt.trim().length > 20 },
    { label: 'Audience set', done: formData.audience.trim().length > 0 },
    { label: 'Output format set', done: formData.output_format.trim().length > 0 },
    { label: 'Tone set', done: formData.tone.trim().length > 0 }
  ]
  const readinessScore = Math.round((readinessChecks.filter(check => check.done).length / readinessChecks.length) * 100)

  const handleSubmit = (e) => {
    e.preventDefault()
    if (previewMode) {
      if (typeof onRequireLogin === 'function') onRequireLogin()
      return
    }
    if (!formData.raw_prompt.trim()) return

    const processedData = {
      ...formData,
      constraints: formData.constraints
        ? formData.constraints.split(/[;,]/).map(s => s.trim()).filter(Boolean)
        : [],
      context_notes: formData.context_notes
        ? formData.context_notes.split(/[;,]/).map(s => s.trim()).filter(Boolean)
        : [],
      compare_models: formData.compare_models
        ? formData.compare_models.split(/[;,]/).map(s => s.trim()).filter(Boolean)
        : [],
      enable_optimization: enableOptimization,
      ab_test_enabled: enableABTest
    }

    onSubmit(processedData)
  }

  const handleChange = (field, value) => {
    setFormData(prev => ({ ...prev, [field]: value }))
  }

  const handleReset = () => {
    setFormData(defaultFormData)
    setAdvancedOpen(false)
    setEnableOptimization(false)
    setEnableABTest(false)
  }

  useEffect(() => {
    if (initialPrompt && initialPrompt !== formData.raw_prompt) {
      setFormData(prev => ({ ...prev, raw_prompt: initialPrompt }))
    }
  }, [initialPrompt])

  return (
    <div className={`rounded-3xl border-2 ${darkMode ? 'border-blue-700 bg-slate-800' : 'bg-white border-slate-200'} p-4 shadow-lg`}>
      
      {/* Header */}
      <div className="space-y-3">
        <div>
          <p className={`text-sm uppercase tracking-[0.2em] ${darkMode ? 'text-blue-400' : 'text-blue-600'}`}>
            AI Co-Pilot Experience
          </p>
          <h2 className={`text-xl font-bold mb-2 ${darkMode ? 'text-white' : 'text-gray-900'}`}>
            Conversation → Refinement → Result
          </h2>
          <p className={`text-sm ${darkMode ? 'text-slate-400' : 'text-slate-600'}`}>
            Start a mentor-style prompt session, refine your request step-by-step, and get polished output.
          </p>
        </div>

        {/* Refinement Steps */}
        <div className="grid gap-2 sm:grid-cols-3">
          {refinementSteps.map((step, index) => (
            <div key={index} className={`rounded-xl border p-2.5 text-sm font-semibold ${
              darkMode ? 'border-slate-600 bg-slate-700 text-slate-200' : 'border-slate-200 bg-slate-50 text-slate-700'
            }`}>
              <span className="block text-xs">Step {index + 1}</span>
              {step}
            </div>
          ))}
        </div>
      </div>

      {/* Form */}
      <form onSubmit={handleSubmit} className="space-y-3 mt-4">

        {/* Prompt Input */}
        <textarea
          className={`input h-28 resize-none ${darkMode ? 'bg-slate-700 text-white' : ''}`}
          placeholder="Describe the result you need..."
          value={formData.raw_prompt}
          onChange={(e) => handleChange('raw_prompt', e.target.value)}
          required
        />
        <p className={`-mt-2 text-xs ${darkMode ? 'text-slate-400' : 'text-slate-500'}`}>
          {formData.raw_prompt.length} characters
        </p>

        {/* Agent Readiness */}
        <div className={`rounded-xl border p-3 ${darkMode ? 'border-slate-600 bg-slate-700' : 'border-slate-200 bg-white'}`}>
          <div className="mb-2 flex items-center justify-between">
            <p className={`text-sm font-semibold ${darkMode ? 'text-slate-100' : 'text-slate-900'}`}>Agent Readiness</p>
            <span className={`text-xs font-semibold ${readinessScore >= 75 ? 'text-emerald-500' : readinessScore >= 50 ? 'text-amber-500' : 'text-rose-500'}`}>
              {readinessScore}%
            </span>
          </div>
          <div className={`mb-2 h-2 w-full rounded-full ${darkMode ? 'bg-slate-600' : 'bg-slate-200'}`}>
            <div
              className={`h-2 rounded-full transition-all ${readinessScore >= 75 ? 'bg-emerald-500' : readinessScore >= 50 ? 'bg-amber-500' : 'bg-rose-500'}`}
              style={{ width: `${readinessScore}%` }}
            />
          </div>
          <div className="grid gap-1 sm:grid-cols-2">
            {readinessChecks.map((item) => (
              <div key={item.label} className={`text-xs ${item.done ? 'text-emerald-500' : darkMode ? 'text-slate-300' : 'text-slate-600'}`}>
                {item.done ? '✓' : '•'} {item.label}
              </div>
            ))}
          </div>
        </div>

        {/* Suggestions */}
        <div className={`rounded-2xl border p-4 ${darkMode ? 'border-slate-600 bg-slate-700' : 'border-slate-200 bg-slate-50'}`}>
          <p className={`text-sm font-semibold mb-2 ${darkMode ? 'text-slate-100' : 'text-slate-900'}`}>Suggestions</p>
          {promptSuggestions.map((s, i) => (
            <div key={i} className={`text-sm ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>{s}</div>
          ))}
        </div>

        {/* Toggle */}
        <div className="flex items-center justify-between">
          <button
            type="button"
            onClick={() => setAdvancedOpen(!advancedOpen)}
            className="flex items-center text-blue-600"
          >
            <Settings className="w-4 h-4 mr-2" />
            Advanced Options
          </button>

          <label className="flex items-center">
            <input
              type="checkbox"
              checked={enableOptimization}
              onChange={(e) => setEnableOptimization(e.target.checked)}
              
              className="mr-2"
            />
            Enable Optimization
          </label>
        </div>
        <label className="flex items-center text-sm">
          <input
            type="checkbox"
            checked={enableABTest}
            onChange={(e) => setEnableABTest(e.target.checked)}
            className="mr-2"
          />
          Enable A/B Test
        </label>

        {/* Advanced */}
        {advancedOpen && (
          <div className="space-y-2">
            <input
              className={`input ${darkMode ? 'bg-slate-700 border-slate-600 text-white placeholder-slate-300' : ''}`}
              placeholder="Audience"
              value={formData.audience}
              onChange={(e) => handleChange('audience', e.target.value)}
            />
            <input
              className={`input ${darkMode ? 'bg-slate-700 border-slate-600 text-white placeholder-slate-300' : ''}`}
              placeholder="Output format (e.g. checklist, email, code)"
              value={formData.output_format}
              onChange={(e) => handleChange('output_format', e.target.value)}
            />
            <input
              className={`input ${darkMode ? 'bg-slate-700 border-slate-600 text-white placeholder-slate-300' : ''}`}
              placeholder="Tone"
              value={formData.tone}
              onChange={(e) => handleChange('tone', e.target.value)}
            />
            <select
              className={`input ${darkMode ? 'bg-slate-700 border-slate-600 text-white' : ''}`}
              value={formData.model_provider}
              onChange={(e) => handleChange('model_provider', e.target.value)}
            >
              <option value="openai" style={darkMode ? { backgroundColor: '#334155', color: '#f8fafc' } : {}}>OpenAI GPT</option>
              <option value="claude" style={darkMode ? { backgroundColor: '#334155', color: '#f8fafc' } : {}}>Claude</option>
              <option value="gemini" style={darkMode ? { backgroundColor: '#334155', color: '#f8fafc' } : {}}>Gemini</option>
              <option value="ollama" style={darkMode ? { backgroundColor: '#334155', color: '#f8fafc' } : {}}>Ollama</option>
              <option value="groq" style={darkMode ? { backgroundColor: '#334155', color: '#f8fafc' } : {}}>Groq</option>
            </select>
            <input
              className={`input ${darkMode ? 'bg-slate-700 border-slate-600 text-white placeholder-slate-300' : ''}`}
              placeholder="Model name"
              value={formData.model_name}
              onChange={(e) => handleChange('model_name', e.target.value)}
            />
            <input
              className={`input ${darkMode ? 'bg-slate-700 border-slate-600 text-white placeholder-slate-300' : ''}`}
              placeholder="Compare models (comma separated)"
              value={formData.compare_models}
              onChange={(e) => handleChange('compare_models', e.target.value)}
            />
          </div>
        )}

        {/* Submit / Reset */}
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <button
            type="button"
            onClick={handleReset}
            disabled={isLoading}
            className={`btn ${darkMode ? 'bg-slate-700 text-slate-100 border border-slate-600' : 'bg-slate-100 text-slate-800'} w-full`}
          >
            Reset
          </button>
          <button
            type="submit"
            disabled={isLoading}
            className="btn btn-primary w-full flex items-center justify-center gap-2"
          >
            {isLoading ? 'Optimizing...' : (
              <>
                <Send className="w-5 h-5" />
                Analyze & Optimize
              </>
            )}
          </button>
        </div>
      </form>
    </div>
  )
}

export default PromptForm