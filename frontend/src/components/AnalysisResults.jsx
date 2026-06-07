import { useState } from 'react'
import { CheckCircle, AlertTriangle, HelpCircle, FileText, Target, Users, MessageSquare, Copy, RefreshCcw, Wand2, Bookmark, Download, ShieldCheck, ChevronLeft, ChevronRight, Beaker, TrendingUp } from 'lucide-react'

function AnalysisResults({ result, historyItems = [], savedPrompts = [], onRegenerate, onRefineWithFeedback, onSaveToLibrary, onExportMarkdown, onSubmitFeedback, onApplyTemplate, onSendToABTest, previewMode = false, onRequireLogin, onViewHistoryItem, darkMode }) {
  const { analysis, raw_prompt, best_prompt, variants, scorecards, optimization_data, debugger_report, cost_estimate, model_info, ab_test, scoring_engine, ai_evaluation, compression_report, predictability_report, auto_fix_report, roi_metrics, roi_audit, workflow_profile, deployment_mode, trust_assurance, confidence, regression, deployment, workflow, report } = result
  const [copyMessage, setCopyMessage] = useState('')
  const [feedbackText, setFeedbackText] = useState('')
  const [rating, setRating] = useState(0)
  const [feedbackStatus, setFeedbackStatus] = useState('')
  const [selectedHistoryFilter, setSelectedHistoryFilter] = useState('all')
  const [selectedSavedFilter, setSelectedSavedFilter] = useState('all')
  const [feedbackHelpfulness, setFeedbackHelpfulness] = useState(null)
  const [quickFeedback, setQuickFeedback] = useState('')

  const currentIndex = historyItems.findIndex(item => item.id === result.id);
  const hasPrevious = currentIndex < historyItems.length - 1 && historyItems.length > 0; // index + 1
  const hasNext = currentIndex > 0; // index - 1
  const canGoBackToLatest = currentIndex === -1 && historyItems.length > 0;

  const getScoreColor = (score) => {
    if (score >= 9) return 'text-green-600'
    if (score >= 7) return 'text-yellow-600'
    return 'text-red-600'
  }

  const getScoreBg = (score) => {
    if (score >= 9) return 'bg-green-100'
    if (score >= 7) return 'bg-yellow-100'
    return 'bg-red-100'
  }

  const copyToClipboard = async (text) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopyMessage('Copied to clipboard!')
      setTimeout(() => setCopyMessage(''), 2500)
    } catch (error) {
      setCopyMessage('Copy failed. Please copy manually.')
      setTimeout(() => setCopyMessage(''), 2500)
    }
  }

  const handleCopyPrompt = () => {
    if (previewMode) {
      if (typeof onRequireLogin === 'function') onRequireLogin()
      return
    }
    copyToClipboard(best_prompt)
  }

  const handleCopyVariantPrompt = (variantPrompt) => {
    if (previewMode) {
      if (typeof onRequireLogin === 'function') onRequireLogin()
      return
    }
    copyToClipboard(variantPrompt || '')
  }

  const handleFeedbackSubmit = () => {
    if (previewMode) {
      if (typeof onRequireLogin === 'function') onRequireLogin()
      return
    }
    if (!rating) {
      setFeedbackStatus('Please select a rating before submitting.')
      return
    }

    if (!feedbackText.trim()) {
      setFeedbackStatus('Please add a short comment about the result.')
      return
    }

    if (typeof onSubmitFeedback === 'function') {
      onSubmitFeedback({ rating, comment: feedbackText.trim() })
    }

    setFeedbackStatus('Feedback submitted. Thank you!')
    setFeedbackText('')
    setRating(0)
    setTimeout(() => setFeedbackStatus(''), 3500)
  }

  const statusChips = []
  if (optimization_data) statusChips.push({ label: 'Optimization enabled', color: 'bg-indigo-100 text-indigo-700' })
  if (analysis.missing_fields && analysis.missing_fields.length > 0) statusChips.push({ label: 'Missing info', color: 'bg-yellow-100 text-yellow-700' })
  if (scorecards && scorecards.some((scorecard) => scorecard.total_score >= 9)) statusChips.push({ label: 'High confidence', color: 'bg-emerald-100 text-emerald-700' })

  const averageScore = scorecards && scorecards.length > 0
    ? Math.round(scorecards.reduce((sum, item) => sum + (item.total_score || 0), 0) / scorecards.length)
    : null

  const readinessLabel = averageScore
    ? averageScore >= 8
      ? 'Ready to use'
      : averageScore >= 6
        ? 'Needs polish'
        : 'Review required'
    : 'Review pending'

  const actionRecommendations = analysis.missing_fields && analysis.missing_fields.length > 0
    ? analysis.missing_fields.map((field) => `Add ${field.replace('_', ' ')}`)
    : ['Use the optimized prompt directly', 'Save the prompt to the library', 'Share this prompt with your team']

  const recentPrompts = historyItems.slice(0, 6)
  const recentDomains = historyItems
    .map((item) => item.analysis?.domain)
    .filter(Boolean)
  const topDomains = Array.from(new Set(recentDomains)).slice(0, 3)
  const promptTypes = Array.from(new Set(historyItems.map((item) => item.analysis?.task_type?.replace('_', ' ') || 'Unknown')))
  const toneOptions = Array.from(new Set(historyItems.map((item) => item.analysis?.tone?.replace('_', ' ') || 'Auto')))
  const filteredHistory = selectedHistoryFilter === 'all'
    ? recentPrompts
    : recentPrompts.filter((item) => {
      const normalized = item.analysis?.task_type?.replace('_', ' ') || 'Unknown'
      return normalized === selectedHistoryFilter || item.analysis?.domain === selectedHistoryFilter || item.analysis?.tone?.replace('_', ' ') === selectedHistoryFilter
    })

  const filteredSaved = selectedSavedFilter === 'all'
    ? savedPrompts
    : savedPrompts.filter((item) => item.title.toLowerCase().includes(selectedSavedFilter.toLowerCase()))

  const quickActions = ['Make more persuasive', 'Make shorter', 'Change tone to professional', 'Focus on business impact']
  const quickFeedbackOptions = ['Helpful', 'More creative please', 'Too long', 'Need a stronger hook']
  const overallHealthScore = averageScore || 6
  const goalProgress = Math.min(100, overallHealthScore * 10)
  const successScore = averageScore ? averageScore * 10 : 60
  const effectivePromptType = variants && variants.length > 0 ? variants[0].name.replace('_', ' ') : analysis.task_type?.replace('_', ' ') || 'Standard'
  const evalScore = ai_evaluation?.score || scoring_engine?.total_score || 0
  const evalBadge = ai_evaluation?.badge || scoring_engine?.badge || 'Needs Work'
  const evalFeedback = ai_evaluation?.feedback || scoring_engine?.feedback || 'No evaluator feedback available yet.'
  const previewBlurClass = previewMode ? 'blur-[2px] pointer-events-none select-none' : ''
  const effectiveWorkflowProfile = roi_audit?.workflow_profile || workflow_profile
  const roiBaseline = roi_audit?.baseline || null
  const roiOptimized = roi_audit?.optimized || null
  const roiDelta = roi_audit?.delta || {}
  const roiTrust = roi_audit?.trust_signals || {}
  const effectiveTrustAssurance = trust_assurance || { confidence, regression, deployment, workflow, report }
  const assuranceConfidence = effectiveTrustAssurance?.confidence || {}
  const assuranceRegression = effectiveTrustAssurance?.regression || {}
  const assuranceDeployment = effectiveTrustAssurance?.deployment || {}
  const assuranceWorkflow = effectiveTrustAssurance?.workflow || {}
  const assuranceReport = effectiveTrustAssurance?.report || {}

  const handleActionSuggestion = (suggestion) => {
    if (previewMode) {
      if (typeof onRequireLogin === 'function') onRequireLogin()
      return
    }
    if (typeof onRefineWithFeedback === 'function') {
      onRefineWithFeedback(suggestion)
    }
    setNotification?.('Suggestion applied: ' + suggestion)
  }

  const handleQuickFeedback = (option) => {
    setQuickFeedback(option)
    setFeedbackText(option)
    setFeedbackHelpfulness(option === 'Helpful' ? 'Yes' : 'No')
  }

  const [notification, setNotification] = useState('')

  return (
    <div className="space-y-6 transition-all duration-300">
      {(hasPrevious || hasNext || canGoBackToLatest) && (
        <div className={`flex items-center justify-between px-4 py-2 rounded-2xl border ${darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white shadow-sm'}`}>
          <div className="flex items-center gap-2">
            <span className={`text-[10px] font-bold uppercase tracking-widest ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>History Navigation</span>
            {currentIndex !== -1 && (
              <span className={`text-xs px-2 py-0.5 rounded-full ${darkMode ? 'bg-slate-700 text-slate-300' : 'bg-slate-100 text-slate-600'}`}>
                {currentIndex + 1} of {historyItems.length}
              </span>
            )}
          </div>
          <div className="flex gap-2">
            <button
              onClick={() => currentIndex !== -1 ? onViewHistoryItem(historyItems[currentIndex + 1]) : onViewHistoryItem(historyItems[0])}
              disabled={!hasPrevious && !canGoBackToLatest}
              className={`inline-flex items-center gap-1 rounded-xl px-3 py-1.5 text-xs font-bold transition-all disabled:opacity-30 ${darkMode ? 'bg-slate-700 text-slate-200 hover:bg-slate-600' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`}
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              Previous
            </button>
            <button
              onClick={() => onViewHistoryItem(historyItems[currentIndex - 1])}
              disabled={!hasNext}
              className={`inline-flex items-center gap-1 rounded-xl px-3 py-1.5 text-xs font-bold transition-all disabled:opacity-30 ${darkMode ? 'bg-slate-700 text-slate-200 hover:bg-slate-600' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`}
            >
              Next
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}
      {previewMode && (
        <div className="rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
          Preview mode: Sign in to run analysis, save prompts, export, and submit feedback.
        </div>
      )}
      {previewMode && (
        <div className="rounded-2xl border border-indigo-200 bg-indigo-50 px-4 py-4 text-sm text-indigo-900">
          <p className="font-semibold">Login to unlock full power</p>
          <p className="mt-1">You are seeing a limited preview with partially blurred results.</p>
          <button
            type="button"
            onClick={onRequireLogin}
            className="mt-3 rounded-md bg-indigo-600 px-3 py-2 text-xs font-semibold text-white hover:bg-indigo-700"
          >
            Login / Signup
          </button>
        </div>
      )}
      <div className="space-y-6">
        <div className="card border-blue-500/20 border-l-4 transition-all duration-300 hover:shadow-md">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h3 className="text-xl font-semibold mb-1">AI Co-Pilot Conversation</h3>
              <p className="text-sm text-slate-600">Review the mentor-guided prompt journey and take action on improvements.</p>
            </div>
            <div className="flex flex-wrap gap-2">
              {statusChips.map((chip, index) => (
                <span key={index} className={`rounded-full px-3 py-1 text-xs font-semibold ${chip.color}`}>
                  {chip.label}
                </span>
              ))}
            </div>
          </div>

          <div className="mt-6 space-y-4">
            <div className="rounded-2xl border border-slate-200 bg-slate-50 p-5">
              <div className="flex items-center gap-2 text-slate-700 mb-3">
                <span className="rounded-full bg-white p-2 text-blue-600 shadow-sm"><MessageSquare className="w-4 h-4" /></span>
                <div>
                  <p className="text-sm uppercase tracking-[0.2em] text-slate-500">User prompt</p>
                  <p className="mt-1 text-base font-medium text-slate-900">What are you trying to achieve?</p>
                </div>
              </div>
              <pre className="whitespace-pre-wrap rounded-2xl bg-white p-4 text-sm text-slate-800 shadow-sm">{raw_prompt}</pre>
            </div>

            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center gap-2 text-slate-700 mb-3">
                <span className="rounded-full bg-slate-100 p-2 text-indigo-600"><Target className="w-4 h-4" /></span>
                <div>
                  <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Analysis summary</p>
                  <p className="mt-1 font-medium text-slate-900">How the agent understands your prompt</p>
                </div>
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <div className="rounded-2xl bg-slate-50 p-4">
                  <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Task type</p>
                  <p className="mt-1 text-sm font-medium text-slate-900">{analysis.task_type?.replace('_', ' ') || 'Unknown'}</p>
                </div>
                <div className="rounded-2xl bg-slate-50 p-4">
                  <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Domain</p>
                  <p className="mt-1 text-sm font-medium text-slate-900">{analysis.domain || 'General'}</p>
                </div>
                <div className="rounded-2xl bg-slate-50 p-4">
                  <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Tone</p>
                  <p className="mt-1 text-sm font-medium text-slate-900">{analysis.tone?.replace('_', ' ') || 'Auto'}</p>
                </div>
                <div className="rounded-2xl bg-slate-50 p-4">
                  <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Output</p>
                  <p className="mt-1 text-sm font-medium text-slate-900">{analysis.output_format || 'Auto-detect'}</p>
                </div>
              </div>

              {analysis.missing_fields && analysis.missing_fields.length > 0 && (
                <div className="mt-4 rounded-2xl bg-yellow-50 p-4 text-sm text-yellow-800">
                  <p className="font-semibold">Missing information</p>
                  <ul className="mt-2 list-disc list-inside space-y-1">
                    {analysis.missing_fields.map((field, index) => (
                      <li key={index}>{field.replace('_', ' ')}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </div>
        </div>

        <div className="space-y-4">
          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm transition-all duration-300 hover:-translate-y-0.5 hover:shadow-md">
            <div className="flex items-center justify-between gap-4 mb-4">
              <div className="flex items-center gap-2 text-slate-700">
                <span className="rounded-full bg-emerald-100 p-2 text-emerald-700"><CheckCircle className="w-4 h-4" /></span>
                <div>
                  <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Refined prompt</p>
                  <p className="mt-1 font-semibold text-slate-900">Prompt improved by your AI mentor</p>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  onClick={previewMode ? onRequireLogin : onRegenerate}
                  className="inline-flex items-center gap-2 rounded-full bg-slate-100 px-3 py-2 text-sm font-semibold text-slate-700 transition-all duration-200 hover:bg-slate-200 hover:scale-[1.02] active:scale-[0.98]"
                >
                  <RefreshCcw className="w-4 h-4" />
                  Regenerate
                </button>
                <button
                  onClick={previewMode ? onRequireLogin : onSaveToLibrary}
                  className="inline-flex items-center gap-2 rounded-full bg-blue-600 px-3 py-2 text-sm font-semibold text-white transition-all duration-200 hover:bg-blue-700 hover:scale-[1.02] active:scale-[0.98]"
                >
                  <Bookmark className="w-4 h-4" />
                  Save to Library
                </button>
                <button
                  onClick={previewMode ? onRequireLogin : onSendToABTest}
                  className="inline-flex items-center gap-2 rounded-full bg-purple-600 px-3 py-2 text-sm font-semibold text-white transition-all duration-200 hover:bg-purple-700 hover:scale-[1.02] active:scale-[0.98]"
                >
                  <Beaker className="w-4 h-4" />
                  Send to A/B Test
                </button>
              </div>
            </div>
            <div className="rounded-2xl bg-slate-50 p-4">
              <pre className={`whitespace-pre-wrap text-sm text-slate-800 font-mono ${previewBlurClass}`}>
                {previewMode ? `${(best_prompt || '').slice(0, 220)}...` : best_prompt}
              </pre>
            </div>
            <div className="mt-4 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={handleCopyPrompt}
                className="inline-flex items-center gap-2 rounded-full bg-indigo-600 px-3 py-2 text-sm font-semibold text-white transition-all duration-200 hover:bg-indigo-700 hover:scale-[1.02] active:scale-[0.98]"
              >
                <Copy className="w-4 h-4" />
                Copy Prompt
              </button>
              <button
                type="button"
                onClick={previewMode ? onRequireLogin : onExportMarkdown}
                className="inline-flex items-center gap-2 rounded-full bg-slate-100 px-3 py-2 text-sm font-semibold text-slate-700 transition-all duration-200 hover:bg-slate-200 hover:scale-[1.02] active:scale-[0.98]"
              >
                <Download className="w-4 h-4" />
                Export Markdown
              </button>
            </div>
            {copyMessage && (
              <div className="mt-4 rounded-2xl bg-emerald-50 px-4 py-3 text-sm text-emerald-800">{copyMessage}</div>
            )}
          </div>

          <div className="grid gap-4 md:grid-cols-2">
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm md:col-span-2">
              <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Prompt Evaluation</p>
              <div className="mt-3 flex items-center gap-3">
                <span className={`rounded-full px-3 py-1 text-xs font-semibold ${
                  evalScore >= 8 ? 'bg-emerald-100 text-emerald-700' : evalScore >= 6 ? 'bg-amber-100 text-amber-700' : 'bg-rose-100 text-rose-700'
                }`}>
                  {evalBadge}
                </span>
                <span className="text-sm font-semibold text-slate-900">{evalScore}/10</span>
              </div>
              <p className="mt-2 text-sm text-slate-700">{evalFeedback}</p>
            </div>
            {roi_audit && (
              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm md:col-span-2">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Buyer ROI Proof</p>
                    <h4 className="mt-1 text-lg font-semibold text-slate-900">
                      {effectiveWorkflowProfile?.name || 'Workflow'} shadow comparison
                    </h4>
                    <p className="mt-1 text-sm text-slate-600">{roi_audit?.aha_moment}</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={`rounded-full px-3 py-1 text-xs font-semibold ${
                      roiTrust?.proof_status === 'strong'
                        ? 'bg-emerald-100 text-emerald-700'
                        : roiTrust?.proof_status === 'watch_quality'
                          ? 'bg-amber-100 text-amber-700'
                          : 'bg-rose-100 text-rose-700'
                    }`}>
                      {roiTrust?.proof_status === 'strong' ? 'Commercial proof' : roiTrust?.proof_status === 'watch_quality' ? 'Watch quality' : 'Needs more proof'}
                    </span>
                    <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold text-slate-700">
                      {deployment_mode === 'shadow' ? 'Shadow mode' : 'Optimized mode'}
                    </span>
                    {assuranceConfidence?.confidence && (
                      <span className="rounded-full bg-indigo-100 px-3 py-1 text-xs font-semibold text-indigo-700">
                        {assuranceConfidence.confidence} confidence
                      </span>
                    )}
                    {assuranceDeployment?.deploy_recommendation && (
                      <span className={`rounded-full px-3 py-1 text-xs font-semibold ${
                        (assuranceDeployment.deploy_recommendation === 'enable' || assuranceDeployment.deploy_recommendation === 'PROCEED')
                          ? 'bg-emerald-100 text-emerald-700'
                          : assuranceDeployment.deploy_recommendation === 'cautious_enable'
                            ? 'bg-amber-100 text-amber-700'
                            : 'bg-rose-100 text-rose-700'
                      }`}>
                        {assuranceDeployment.deploy_recommendation.replace('_', ' ')}
                      </span>
                    )}
                    {assuranceDeployment?.statistically_proven && (
                      <span className="rounded-full bg-blue-100 px-3 py-1 text-xs font-semibold text-blue-700 flex items-center gap-1">
                        <Wand2 className="h-3 w-3" /> Statistically Proven
                      </span>
                    )}
                    {roi_audit?.measurement_method?.evidence_class && (
                      <span className={`rounded-full px-3 py-1 text-xs font-semibold flex items-center gap-1 ${
                        roi_audit.measurement_method.evidence_class === 'measured'
                          ? 'bg-emerald-100 text-emerald-700'
                          : roi_audit.measurement_method.evidence_class === 'pending'
                            ? 'bg-slate-100 text-slate-500'
                            : 'bg-amber-100 text-amber-700'
                      }`} title={
                        roi_audit.measurement_method.evidence_class === 'measured'
                          ? 'Quality scores verified by LLM-as-Judge evaluation'
                          : roi_audit.measurement_method.evidence_class === 'pending'
                            ? 'LLM-Judge evaluation in progress'
                            : 'Quality estimated via heuristic proxy — not yet verified by LLM judge'
                      }>
                        <ShieldCheck className="h-3 w-3" />
                        {roi_audit.measurement_method.evidence_class === 'measured' ? 'Measured' : roi_audit.measurement_method.evidence_class === 'pending' ? 'Evaluating...' : 'Modeled'}
                      </span>
                    )}
                  </div>
                </div>

                <div className="mt-5 mb-5 flex flex-col md:flex-row items-center justify-between bg-slate-50 border border-slate-200 rounded-2xl p-5 shadow-sm">
                  <div className="flex-1">
                    <p className="text-xs uppercase tracking-[0.18em] text-slate-500 font-bold mb-1">Enterprise Value View</p>
                    <div className="flex items-baseline gap-2">
                      <h3 className="text-3xl font-extrabold text-emerald-600">
                        ${(Number(roiDelta?.cost_saved_usd || 0) * 1000000).toLocaleString(undefined, {minimumFractionDigits: 0, maximumFractionDigits: 0})}
                      </h3>
                      <span className="text-sm font-semibold text-slate-500">projected annual savings / 1M runs</span>
                    </div>
                    <p className="mt-1 text-xs text-slate-500">Based on {(Number(roiDelta?.cost_saved_pct || 0)).toFixed(1)}% optimization of {roiBaseline?.model || 'baseline'}.</p>
                  </div>
                  
                  <div className="mt-4 md:mt-0 ml-0 md:ml-6 flex items-center gap-3">
                    {(assuranceDeployment?.deploy_recommendation === 'enable' || assuranceDeployment?.deploy_recommendation === 'PROCEED') ? (
                      <button className="bg-slate-900 text-white font-bold py-3 px-8 rounded-xl hover:bg-slate-800 hover:shadow-lg transition-all transform hover:-translate-y-0.5 whitespace-nowrap">
                        Deploy to Production
                      </button>
                    ) : (
                      <button className="bg-slate-200 text-slate-500 font-bold py-3 px-8 rounded-xl cursor-not-allowed whitespace-nowrap">
                        Not Ready for Deploy
                      </button>
                    )}
                  </div>
                </div>

                <div className="mt-5 mb-5 flex flex-col md:flex-row items-center justify-between bg-slate-50 border border-slate-200 rounded-2xl p-5 shadow-sm">
                  <div className="flex-1">
                    <p className="text-xs uppercase tracking-[0.18em] text-slate-500 font-bold mb-1">Enterprise Value View</p>
                    <div className="flex items-baseline gap-2">
                      <h3 className="text-3xl font-extrabold text-emerald-600">
                        ${(Number(roiDelta?.cost_saved_usd || 0) * 1000000).toLocaleString(undefined, {minimumFractionDigits: 0, maximumFractionDigits: 0})}
                      </h3>
                      <span className="text-sm font-semibold text-slate-500">projected annual savings / 1M runs</span>
                    </div>
                    <p className="mt-1 text-xs text-slate-500">Based on {(Number(roiDelta?.cost_saved_pct || 0)).toFixed(1)}% optimization of {roiBaseline?.model || 'baseline'}.</p>
                  </div>
                  
                  <div className="mt-4 md:mt-0 ml-0 md:ml-6 flex items-center gap-3">
                    {(assuranceDeployment?.deploy_recommendation === 'enable' || assuranceDeployment?.deploy_recommendation === 'PROCEED') ? (
                      <button className="bg-slate-900 text-white font-bold py-3 px-8 rounded-xl hover:bg-slate-800 hover:shadow-lg transition-all transform hover:-translate-y-0.5 whitespace-nowrap">
                        Deploy to Production
                      </button>
                    ) : (
                      <button className="bg-slate-200 text-slate-500 font-bold py-3 px-8 rounded-xl cursor-not-allowed whitespace-nowrap">
                        Not Ready for Deploy
                      </button>
                    )}
                  </div>
                </div>

                <div className="mt-5 grid gap-4 md:grid-cols-4">
                  <div className="rounded-2xl bg-rose-50 p-4">
                    <p className="text-xs uppercase tracking-[0.18em] text-rose-600">Baseline Cost</p>
                    <p className="mt-2 text-xl font-semibold text-slate-900">${Number(roiBaseline?.estimated_cost_usd || 0).toFixed(4)}</p>
                    <p className="mt-1 text-xs text-slate-600">{roiBaseline?.model || 'baseline model'}</p>
                  </div>
                  <div className="rounded-2xl bg-emerald-50 p-4">
                    <p className="text-xs uppercase tracking-[0.18em] text-emerald-700">Optimized Cost</p>
                    <p className="mt-2 text-xl font-semibold text-slate-900">${Number(roiOptimized?.actual_cost_usd || 0).toFixed(4)}</p>
                    <p className="mt-1 text-xs text-slate-600">{roiOptimized?.model || model_info?.model || 'optimized model'}</p>
                  </div>
                  <div className="rounded-2xl bg-cyan-50 p-4">
                    <p className="text-xs uppercase tracking-[0.18em] text-cyan-700">Net Savings</p>
                    <p className="mt-2 text-xl font-semibold text-slate-900">${Number(roiDelta?.cost_saved_usd || 0).toFixed(4)}</p>
                    <p className="mt-1 text-xs text-slate-600">{Number(roiDelta?.cost_saved_pct || 0).toFixed(2)}% vs baseline</p>
                  </div>
                  <div className="rounded-2xl bg-slate-100 p-4">
                    <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Quality Delta</p>
                    <p className="mt-2 text-xl font-semibold text-slate-900">{Number(roiDelta?.quality_delta || 0) >= 0 ? '+' : ''}{roiDelta?.quality_delta || 0}</p>
                    <p className="mt-1 text-xs text-slate-600">Rule-based prompt score change</p>
                  </div>
                </div>

                <div className="mt-4 grid gap-4 md:grid-cols-3">
                  <div className="rounded-2xl border border-slate-200 p-4">
                    <div className="flex items-center gap-2 text-slate-700">
                      <TrendingUp className="h-4 w-4" />
                      <p className="text-sm font-semibold">Workflow fit</p>
                    </div>
                    <p className="mt-2 text-sm text-slate-600">{effectiveWorkflowProfile?.headline || effectiveWorkflowProfile?.one_liner || 'This request now carries a workflow-specific ROI story.'}</p>
                  </div>
                  <div className="rounded-2xl border border-slate-200 p-4">
                    <div className="flex items-center gap-2 text-slate-700">
                      <ShieldCheck className="h-4 w-4" />
                      <p className="text-sm font-semibold">Trust signals</p>
                    </div>
                    <p className="mt-2 text-sm text-slate-600">
                      Trace ID {roiTrust?.trace_id || 'n/a'} with {roiTrust?.fallback_triggered ? 'fallback activity recorded' : 'no fallback activity recorded'}.
                    </p>
                  </div>
                  <div className="rounded-2xl border border-slate-200 p-4">
                    <div className="flex items-center gap-2 text-slate-700">
                      <AlertTriangle className="h-4 w-4" />
                      <p className="text-sm font-semibold">Control-plane overhead</p>
                    </div>
                    <p className="mt-2 text-sm text-slate-600">
                      {Number(roiDelta?.control_plane_overhead_ms || 0).toFixed(0)} ms observed across routing, guardrails, and validation.
                    </p>
                  </div>
                </div>

                {assuranceRegression?.regression_detected && (
                  <div className="mt-4 rounded-2xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
                    <p className="font-semibold">Regression alert</p>
                    <p className="mt-1">{assuranceRegression.alert}</p>
                    <p className="mt-2 text-xs uppercase tracking-[0.18em] text-amber-700">
                      Recommended action: {assuranceRegression.recommended_action}
                    </p>
                  </div>
                )}

                {effectiveTrustAssurance?.report && (
                  <div className="mt-4 grid gap-4 md:grid-cols-2">
                    <div className="rounded-2xl border border-slate-200 p-4">
                      <p className="text-sm font-semibold text-slate-800">Trust Summary</p>
                      <p className="mt-2 text-sm text-slate-600">{assuranceReport.summary}</p>
                      <p className="mt-2 text-sm text-slate-600">{assuranceReport.recommendation}</p>
                      <div className="mt-3 space-y-1 text-sm text-slate-600">
                        <p>Cost comparison: {assuranceReport.cost_savings}</p>
                        <p>Quality impact: {assuranceReport.quality_impact}</p>
                        <p>Latency impact: {assuranceReport.latency_impact}</p>
                      </div>
                      <div className="mt-3 space-y-1 text-sm text-slate-600">
                        <p>Based on: {assuranceConfidence?.based_on || 'n/a'}</p>
                        <p>Sample size: {assuranceConfidence?.sample_size ?? 0}</p>
                        <p>Stability: {assuranceConfidence?.stability || 'unknown'}</p>
                        <p>Risk level: {assuranceDeployment?.risk_level || 'unknown'}</p>
                      </div>
                      {assuranceReport?.trace_highlights?.length > 0 && (
                        <div className="mt-3 space-y-1 text-sm text-slate-600">
                          {assuranceReport.trace_highlights.filter(Boolean).map((highlight, index) => (
                            <p key={index}>{highlight}</p>
                          ))}
                        </div>
                      )}
                    </div>
                    <div className="rounded-2xl border border-slate-200 p-4">
                      <p className="text-sm font-semibold text-slate-800">Workflow Template</p>
                      <p className="mt-2 text-sm text-slate-600">{assuranceWorkflow?.applied_template || 'Balanced Enterprise Baseline'}</p>
                      <p className="mt-2 text-sm text-slate-600">{assuranceWorkflow?.optimization_focus}</p>
                      <div className="mt-3 space-y-1 text-sm text-slate-600">
                        <p>Model strategy: {assuranceWorkflow?.recommended_settings?.model_strategy || 'n/a'}</p>
                        <p>Validation level: {assuranceWorkflow?.recommended_settings?.validation_level || 'n/a'}</p>
                        <p>Fallback policy: {assuranceWorkflow?.recommended_settings?.fallback_policy || 'n/a'}</p>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )}
            
            <details className="group mt-6">
              <summary className="cursor-pointer flex items-center justify-between bg-slate-50 border border-slate-200 p-4 rounded-2xl hover:bg-slate-100 transition-colors list-none outline-none">
                <span className="font-semibold text-slate-700">Advanced Diagnostics & Heuristics</span>
                <span className="text-slate-400 group-open:rotate-180 transition-transform">▼</span>
              </summary>
              <div className="mt-4 grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
              <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Cost Analyzer</p>
              <p className="mt-2 text-sm text-slate-700">Provider: {model_info?.provider || 'auto'} ({model_info?.model || 'default'})</p>
              <p className="text-sm text-slate-700">Estimated tokens: {cost_estimate?.estimated_total_tokens || 0}</p>
              <p className="text-sm font-semibold text-slate-900">Estimated cost: INR {cost_estimate?.estimated_cost_inr || 0}</p>
              {compression_report && (
                <p className="mt-2 text-sm font-semibold text-emerald-700">
                  Saved {Math.round(compression_report?.reduction_pct || 0)}% tokens, INR {compression_report?.cost_saved_inr || 0} saved
                </p>
              )}
              {roi_metrics?.control_plane_overhead_ms !== undefined && (
                <p className="mt-2 text-sm text-slate-700">
                  Control-plane overhead: {roi_metrics?.control_plane_overhead_ms || 0} ms
                </p>
              )}
            </div>
            <div className={`rounded-2xl border p-5 shadow-sm relative overflow-hidden ${darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'}`}>
              <p className="text-sm uppercase tracking-[0.2em] text-slate-500 mb-3">AI Prompt Debugger & Risk Audit</p>
              
              {debugger_report?.locked ? (
                <div className="space-y-3">
                  <div className="blur-[3px] select-none space-y-2 opacity-50">
                    <p className="text-sm text-slate-700">Ambiguity: Low</p>
                    <p className="text-sm text-slate-700">Risk Audit: [Protected]</p>
                  </div>
                  <div className="absolute inset-0 flex flex-col items-center justify-center bg-white/40 dark:bg-slate-800/60 backdrop-blur-[1px] p-4 text-center">
                    <ShieldCheck className="h-6 w-6 text-indigo-600 mb-2" />
                    <p className="text-xs font-bold text-indigo-900 dark:text-indigo-200 uppercase tracking-wider">{debugger_report.message}</p>
                    <button className="mt-2 text-[10px] font-bold text-indigo-600 underline">View Pro Plans</button>
                  </div>
                </div>
              ) : (
                <div className="space-y-3">
                  <div className="flex items-center justify-between gap-4">
                    <span className="text-sm text-slate-600 dark:text-slate-400">Ambiguity Score</span>
                    <span className={`text-sm font-bold ${debugger_report?.ambiguity_score < 0.3 ? 'text-emerald-600' : 'text-amber-600'}`}>
                      {debugger_report?.ambiguity_score ? (debugger_report.ambiguity_score * 100).toFixed(0) + '%' : 'Low'}
                    </span>
                  </div>
                  <div className="space-y-1.5">
                    <p className="text-[10px] uppercase font-bold text-slate-400">Risk Audit</p>
                    {debugger_report?.risk_audit?.map((risk, i) => (
                      <div key={i} className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
                        <div className="h-1.5 w-1.5 rounded-full bg-indigo-500" />
                        {risk}
                      </div>
                    )) || <p className="text-sm text-slate-500italic">No risks detected</p>}
                  </div>
                  {debugger_report?.optimization_metrics && (
                    <div className="mt-2 pt-2 border-t border-slate-100 dark:border-slate-700">
                      <p className="text-[10px] uppercase font-bold text-slate-400 mb-1">Expert Metrics</p>
                      <div className="flex flex-wrap gap-2">
                        {Object.entries(debugger_report.optimization_metrics).map(([key, val]) => (
                          <span key={key} className="text-[10px] bg-indigo-50 dark:bg-indigo-900/40 text-indigo-700 dark:text-indigo-300 px-2 py-0.5 rounded-md border border-indigo-100 dark:border-indigo-800">
                            {key.replace('_', ' ')}: {val}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                  {debugger_report?.suggested_fixes?.length > 0 && (
                    <div className="mt-2 pt-2 border-t border-slate-100 dark:border-slate-700">
                      <p className="text-[10px] uppercase font-bold text-slate-400 mb-1">Suggested fixes</p>
                      <p className="text-sm text-slate-700 dark:text-slate-300">{debugger_report.suggested_fixes[0]}</p>
                    </div>
                  )}
                </div>
              )}
            </div>
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
              <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Predictability</p>
              <p className="mt-2 text-sm text-slate-700">Consistency: {predictability_report?.consistency_pct ?? scoring_engine?.predictability?.consistency_pct ?? 0}%</p>
              <p className="text-sm text-slate-700">Hallucination risk: {predictability_report?.hallucination_risk ?? scoring_engine?.predictability?.hallucination_risk ?? 'unknown'}</p>
              <p className="text-sm font-semibold text-slate-900">Structure reliability: {predictability_report?.structure_reliability ?? scoring_engine?.predictability?.structure_reliability ?? 'unknown'}</p>
              {auto_fix_report?.enabled && (
                <p className="mt-2 text-xs text-indigo-700">Auto-fix attempts: {auto_fix_report.attempts || 0} | Final compliance: {auto_fix_report.final_compliance_score || 0}%</p>
              )}
            </div>
              </div>
            </details>
          </div>

          {variants && variants.length > 0 && (
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center gap-2 text-slate-700 mb-4">
                <span className="rounded-full bg-orange-100 p-2 text-orange-700"><Target className="w-4 h-4" /></span>
                <div>
                  <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Prompt Variants</p>
                  <p className="mt-1 font-semibold text-slate-900">Alternative prompt versions</p>
                </div>
              </div>
              <div className="space-y-4">
                {variants.slice(0, previewMode ? 1 : variants.length).map((variant, index) => (
                  <div key={index} className="rounded-2xl border border-slate-200 bg-slate-50 p-4">
                    <div className="flex items-center justify-between gap-3 mb-3">
                      <div>
                        <p className="text-sm font-semibold text-slate-900 capitalize">{variant.name} variant</p>
                        <p className="text-sm text-slate-600">{variant.use_case}</p>
                      </div>
                      <button
                        type="button"
                        onClick={() => handleCopyVariantPrompt(variant.prompt)}
                        className="inline-flex items-center gap-2 rounded-full bg-slate-100 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-200"
                      >
                        <Copy className="w-4 h-4" />
                        Copy Prompt
                      </button>
                    </div>
                    <pre className={`whitespace-pre-wrap rounded-2xl bg-white p-4 text-sm text-slate-800 ${previewBlurClass}`}>
                      {previewMode ? `${(variant.prompt || '').slice(0, 140)}...` : variant.prompt}
                    </pre>
                  </div>
                ))}
              </div>
            </div>
          )}

          {ab_test?.enabled && (
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
              <p className="text-sm uppercase tracking-[0.2em] text-slate-500">A/B Test Result</p>
              <p className="mt-2 text-sm text-slate-700">
                Winner: <span className="font-semibold text-slate-900">{ab_test?.winner?.name || 'N/A'}</span>
                {' '}({ab_test?.winner?.score || 0}/10)
              </p>
              {ab_test?.variants_ranked?.length > 0 && (
                <ul className="mt-3 space-y-1 text-sm text-slate-700">
                  {ab_test.variants_ranked.map((item) => (
                    <li key={`${item.name}-${item.rank}`}>#{item.rank} {item.name} - weighted {item.weighted_score}</li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <div className="grid gap-6 xl:grid-cols-[1.2fr_0.8fr]">
            <div className="space-y-4">
              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
                <div className="flex items-center gap-2 text-slate-700 mb-4">
                  <span className="rounded-full bg-slate-100 p-2 text-slate-700"><Users className="w-4 h-4" /></span>
                  <div>
                    <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Performance insights</p>
                    <p className="mt-1 font-semibold text-slate-900">Health, goals, and prompt energy</p>
                  </div>
                </div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <div className="rounded-2xl bg-slate-50 p-4">
                    <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Goal progress</p>
                    <p className="mt-2 text-lg font-semibold text-slate-900">{goalProgress}%</p>
                    <div className="mt-3 h-2 overflow-hidden rounded-full bg-slate-200">
                      <div className="h-2 rounded-full bg-blue-600" style={{ width: `${goalProgress}%` }} />
                    </div>
                  </div>
                  <div className="rounded-2xl bg-slate-50 p-4">
                    <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Success score</p>
                    <p className="mt-2 text-lg font-semibold text-slate-900">{successScore}/100</p>
                    <p className="text-sm text-slate-600 mt-1">Outcome-oriented prompt performance.</p>
                  </div>
                  <div className="rounded-2xl bg-slate-50 p-4">
                    <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Most effective prompt type</p>
                    <p className="mt-2 text-lg font-semibold text-slate-900">{effectivePromptType}</p>
                  </div>
                  <div className="rounded-2xl bg-slate-50 p-4">
                    <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Prompt health</p>
                    <p className="mt-2 text-lg font-semibold text-slate-900">{readinessLabel}</p>
                    {averageScore !== null && <p className="text-sm text-slate-600 mt-1">Average score: {averageScore}/10</p>}
                  </div>
                </div>
              </div>

              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
                <div className="flex items-center gap-2 text-slate-700 mb-4">
                  <span className="rounded-full bg-amber-100 p-2 text-amber-700"><AlertTriangle className="w-4 h-4" /></span>
                  <div>
                    <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Interactive follow-up</p>
                    <p className="mt-1 font-semibold text-slate-900">Next prompt refinements</p>
                  </div>
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  {quickActions.map((action, index) => (
                    <button
                      key={index}
                      type="button"
                      onClick={() => handleActionSuggestion(action)}
                      className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm font-semibold text-slate-700 hover:bg-slate-100"
                    >
                      {action}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <aside className="space-y-4">
              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
                <div className="flex items-center gap-2 text-slate-700 mb-4">
                  <span className="rounded-full bg-slate-100 p-2 text-slate-700"><Users className="w-4 h-4" /></span>
                  <div>
                    <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Recent improvements</p>
                    <p className="mt-1 font-semibold text-slate-900">What changed after analysis</p>
                  </div>
                </div>
                <ul className="space-y-2 text-sm text-slate-700">
                  {actionRecommendations.slice(0, 4).map((item, index) => (
                    <li key={index} className="rounded-2xl bg-slate-50 p-3">{item}</li>
                  ))}
                </ul>
              </div>

              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
                <div className="flex items-center gap-2 text-slate-700 mb-4">
                  <span className="rounded-full bg-indigo-100 p-2 text-indigo-700"><Target className="w-4 h-4" /></span>
                  <div>
                    <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Top domains used</p>
                    <p className="mt-1 font-semibold text-slate-900">Frequently analyzed categories</p>
                  </div>
                </div>
                {topDomains.length > 0 ? (
                  <div className="space-y-2">
                    {topDomains.map((domain, index) => (
                      <div key={index} className="rounded-2xl bg-slate-50 p-3 text-sm text-slate-700">{domain}</div>
                    ))}
                  </div>
                ) : (
                  <p className="text-sm text-slate-500">No domain usage yet. Run more analyses to populate this panel.</p>
                )}
              </div>
            </aside>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center gap-2 text-slate-700 mb-4">
              <span className="rounded-full bg-slate-100 p-2 text-slate-700"><Users className="w-4 h-4" /></span>
              <div>
                <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Saved templates</p>
                <p className="mt-1 font-semibold text-slate-900">Reuse your best prompts</p>
              </div>
            </div>
            {savedPrompts.length > 0 ? (
              <div className="space-y-3">
                {savedPrompts.slice(0, 4).map((item) => (
                  <div key={item.id} className="rounded-2xl bg-slate-50 p-4">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="text-sm font-semibold text-slate-900">{item.title}</p>
                        <p className="text-xs text-slate-500">{new Date(item.created_at).toLocaleDateString()}</p>
                      </div>
                      <button
                        type="button"
                        onClick={() => onApplyTemplate && onApplyTemplate(item.raw_prompt)}
                        className="rounded-full bg-blue-600 px-3 py-2 text-xs font-semibold text-white hover:bg-blue-700"
                      >
                        Load
                      </button>
                    </div>
                    <p className="mt-3 text-sm text-slate-700 line-clamp-3">{item.raw_prompt}</p>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-sm text-slate-500">Save your first optimized prompt to build a reusable template library.</p>
            )}
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center gap-2 text-slate-700 mb-4">
              <span className="rounded-full bg-blue-100 p-2 text-blue-700"><FileText className="w-4 h-4" /></span>
              <div>
                <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Prompt feedback</p>
                <p className="mt-1 font-semibold text-slate-900">Tell us what you want next</p>
              </div>
            </div>
            <div className="grid gap-2 sm:grid-cols-2">
              {quickFeedbackOptions.map((option) => (
                <button
                  key={option}
                  type="button"
                  onClick={() => handleQuickFeedback(option)}
                  className={`rounded-2xl border px-4 py-3 text-sm font-semibold ${quickFeedback === option ? 'bg-blue-600 text-white' : 'bg-slate-50 text-slate-700 hover:bg-slate-100'}`}
                >
                  {option}
                </button>
              ))}
            </div>
            {feedbackHelpfulness && (
              <p className="mt-4 text-sm text-slate-600">Feedback saved: {feedbackHelpfulness === 'Yes' ? 'Helpful' : 'Received'}</p>
            )}
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center gap-2 text-slate-700 mb-4">
              <span className="rounded-full bg-slate-100 p-2 text-slate-700"><HelpCircle className="w-4 h-4" /></span>
              <div>
                <p className="text-sm uppercase tracking-[0.2em] text-slate-500">Clarifying questions</p>
                <p className="mt-1 font-semibold text-slate-900">Suggested follow-up questions</p>
              </div>
            </div>
            {analysis.clarifying_questions && analysis.clarifying_questions.length > 0 ? (
              <ul className="space-y-3 text-sm text-slate-700">
                {analysis.clarifying_questions.map((question, index) => (
                  <li key={index} className="rounded-2xl bg-slate-50 p-4">{question}</li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-slate-500">No clarifying questions were generated.</p>
            )}
            <button
              onClick={previewMode ? onRequireLogin : onRefineWithFeedback}
              className="mt-4 inline-flex items-center gap-2 rounded-full bg-slate-100 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-200"
            >
              <Wand2 className="w-4 h-4" />
              Refine with feedback
            </button>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center gap-2 text-slate-700 mb-4">
              <span className="rounded-full bg-blue-100 p-2 text-blue-700"><FileText className="w-4 h-4" /></span>
              <div>
                <p className="text-sm uppercase tracking-[0.2em] text-slate-500">User Feedback</p>
                <p className="mt-1 font-semibold text-slate-900">Share how useful this result was</p>
              </div>
            </div>
            <div className="grid gap-3">
              <div>
                <p className="text-sm text-slate-600 mb-2">Rating</p>
                <div className="flex gap-2">
                  {[1, 2, 3, 4, 5].map((value) => (
                    <button
                      key={value}
                      type="button"
                      onClick={() => setRating(value)}
                      className={`rounded-full px-3 py-2 text-sm font-semibold ${rating === value ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`}
                    >
                      {value}
                    </button>
                  ))}
                </div>
              </div>
              <div>
                <label className="block text-sm font-medium text-slate-700 mb-2">Feedback comment</label>
                <textarea
                  value={feedbackText}
                  onChange={(e) => setFeedbackText(e.target.value)}
                  className="input h-28 w-full resize-none"
                  placeholder="Tell us what worked or what could improve"
                />
              </div>
              <button
                type="button"
                onClick={handleFeedbackSubmit}
                className="inline-flex items-center justify-center rounded-full bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
              >
                Submit Feedback
              </button>
              {feedbackStatus && (
                <div className="rounded-2xl bg-emerald-50 px-4 py-3 text-sm text-emerald-800">{feedbackStatus}</div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

export default AnalysisResults
