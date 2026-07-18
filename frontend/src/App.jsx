import { useEffect, useCallback, Suspense, lazy } from 'react';
import { Routes, Route, useNavigate, useLocation } from 'react-router-dom';
import { AuthProvider, useAuth } from './contexts/AuthContext';
import MainLayout from './components/MainLayout';
import HomeView from './components/HomeView';
import StreamingContainer from './components/streaming/StreamingContainer';
import ConsolePage from './components/ConsolePage';
import ClarifyingPage from './components/ClarifyingPage';
import ScorecardPage from './components/ScorecardPage';
import CookieBanner from './components/CookieBanner';
import PrivateRoute from './components/PrivateRoute';
import api from './api';
import { API_BASE_URL } from './config';
import { useAnalyzeJob } from './hooks/useAnalyzeJob';
import { useAppStore } from './store/appStore';
import { EXPERT_PROMPTS, FREE_PROMPT_LIMIT, SOFT_NUDGE_AT } from './lib/constants.js';

const AnalyticsDashboard = lazy(() => import('./components/AnalyticsDashboard'));
const ResultsView = lazy(() => import('./components/ResultsView'));
const HistoryView = lazy(() => import('./components/HistoryView'));
const LibraryView = lazy(() => import('./components/LibraryView'));
const PricingView = lazy(() => import('./components/PricingView'));
const ABTestView = lazy(() => import('./components/ABTestView'));
const ByokManager = lazy(() => import('./components/ByokManager'));
const DashboardView = lazy(() => import('./components/workspace/DashboardView'));
const NocDashboardView = lazy(() => import('./components/workspace/NocDashboardView'));
const EconomicsDashboardView = lazy(() => import('./components/workspace/EconomicsDashboardView'));
const SimulationStudioView = lazy(() => import('./components/workspace/SimulationStudioView'));
const GovernanceLedgerView = lazy(() => import('./components/workspace/GovernanceLedgerView'));
const CopilotWorkspaceView = lazy(() => import('./components/workspace/CopilotWorkspaceView'));
const AgentSwarmView = lazy(() => import('./components/workspace/AgentSwarmView'));
const FederationRegistryView = lazy(() => import('./components/workspace/FederationRegistryView'));
const GodModeView = lazy(() => import('./components/workspace/GodModeView'));
// Legal & compliance pages (lazy)
const PrivacyPolicy = lazy(() => import('./components/legal/PrivacyPolicy'));
const TermsOfService = lazy(() => import('./components/legal/TermsOfService'));
const CookiePolicy = lazy(() => import('./components/legal/CookiePolicy'));
const PrivacySettings = lazy(() => import('./components/PrivacySettings'));
// PromptPilot Intelligence Dashboard
const PromptPilotDashboard = lazy(() => import('./pages/intelligence/PromptPilotDashboard'));

// â”€â”€ Suspense fallback â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
const PageSpinner = () => (
  <div className="flex items-center justify-center py-20" data-testid="page-spinner">
    <div className="h-8 w-8 animate-spin rounded-full border-b-2 border-indigo-600" />
  </div>
);

// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// AppContent â€” main wiring component (inside Router + Auth)
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
const AppContent = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const useV2Jobs = import.meta.env.VITE_ENABLE_ASYNC_JOBS !== '0';
  const { user, logout, isAuthenticated, loading, getAuthHeaders } = useAuth();
  const analyzeJob = useAnalyzeJob();

  // â”€â”€ Zustand store selectors â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  const darkMode = useAppStore((s) => s.darkMode);
  const setNotification = useAppStore((s) => s.setNotification);
  const analysisResult = useAppStore((s) => s.analysisResult);
  const setAnalysisResult = useAppStore((s) => s.setAnalysisResult);
  const lastFormData = useAppStore((s) => s.lastFormData);
  const setLastFormData = useAppStore((s) => s.setLastFormData);
  const isLoading = useAppStore((s) => s.isLoading);
  const setIsLoading = useAppStore((s) => s.setIsLoading);
  const setError = useAppStore((s) => s.setError);
  const selectedPrompt = useAppStore((s) => s.selectedPrompt);
  const setSelectedPrompt = useAppStore((s) => s.setSelectedPrompt);
  const showAuthScreen = useAppStore((s) => s.showAuthScreen);
  const openAuth = useAppStore((s) => s.openAuth);
  const closeAuth = useAppStore((s) => s.closeAuth);
  const savedPrompts = useAppStore((s) => s.savedPrompts);
  const addSavedPrompt = useAppStore((s) => s.addSavedPrompt);
  const historyItems = useAppStore((s) => s.historyItems);
  const setHistoryItems = useAppStore((s) => s.setHistoryItems);
  const addHistoryEntry = useAppStore((s) => s.addHistoryEntry);
  const clearHistory = useAppStore((s) => s.clearHistory);
  const addFeedback = useAppStore((s) => s.addFeedback);
  const userPlan = useAppStore((s) => s.userPlan);
  const setUserPlan = useAppStore((s) => s.setUserPlan);
  const resetUserPlan = useAppStore((s) => s.resetUserPlan);
  const notification = useAppStore((s) => s.notification);
  const clearNotification = useAppStore((s) => s.clearNotification);

  // â”€â”€ Auto-clear notification after 3 seconds â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  useEffect(() => {
    if (notification) {
      const timer = setTimeout(clearNotification, 3000);
      return () => clearTimeout(timer);
    }
  }, [notification, clearNotification]);

  // â”€â”€ Auto-open auth modal when navigated here from a PrivateRoute redirect â”€â”€
  useEffect(() => {
    if (location.state?.requireLogin && !isAuthenticated) {
      openAuth('login');
    }
  }, [location.state]);

  // â”€â”€ After auth success, close modal & resume â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  useEffect(() => {
    if (isAuthenticated && showAuthScreen) {
      closeAuth();
      if (lastFormData) {
        handleAnalysis(lastFormData);
      }
    }
  }, [isAuthenticated]);

  // â”€â”€ Sync history & subscription from server â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  useEffect(() => {
    if (isAuthenticated) {
      // Use api.get() â€” always fetches a fresh Supabase session token,
      // avoids the stale in-memory token race on page load.
      api.get('/api/v1/user/analyses')
        .then(({ data }) => {
          const analyses = Array.isArray(data)
            ? data
            : Array.isArray(data?.analyses)
            ? data.analyses
            : [];
          if (analyses.length > 0) {
            const serverHistory = analyses.map((item) => ({
              id: item.id,
              raw_prompt: item.raw_prompt,
              best_prompt: item.best_prompt,
              analysis: {
                task_type: item.task_type || item.analysis?.task_type,
                domain: item.analysis_domain || item.analysis?.domain,
                tone: item.analysis_tone || item.analysis?.tone,
                scorecards: item.scorecards || item.analysis?.scorecards || [],
                clarifying_questions:
                  item.clarifying_questions ||
                  item.analysis?.clarifying_questions ||
                  [],
              },
              created_at: item.created_at,
            }));
            setHistoryItems(serverHistory);
          }
        })
        .catch((err) => console.error('History sync failed:', err));

      api.get('/api/v1/user/subscription')
        .then(({ data }) => setUserPlan(data))
        .catch((err) => console.error('Subscription sync failed:', err));
    } else {
      resetUserPlan();
    }
  }, [isAuthenticated]);

  // â”€â”€ V2 async job watchers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  useEffect(() => {
    if (!useV2Jobs || !analyzeJob.result) return;
    setError(null);
    setIsLoading(false);
    setNotification('');
    applyAnalysisResult(analyzeJob.result);
  }, [analyzeJob.result, useV2Jobs]);

  useEffect(() => {
    if (!useV2Jobs || !analyzeJob.error) return;
    setIsLoading(false);
    setError(analyzeJob.error);
  }, [analyzeJob.error, useV2Jobs]);

  useEffect(() => {
    if (!useV2Jobs || !analyzeJob.job?.status) return;
    const status = analyzeJob.job.status;
    if (status === 'queued') setNotification('Analysis queued...');
    else if (status === 'running') setNotification('Analysis running...');
    else if (status === 'completed') setNotification('Analysis completed.');
    else if (status === 'failed') setNotification('Analysis failed.');
  }, [analyzeJob.job, useV2Jobs]);

  // â”€â”€ Core helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  const applyAnalysisResult = useCallback(
    (result) => {
      setAnalysisResult(result);
      addHistoryEntry(result);
      navigate('/chat');
    },
    [isAuthenticated]
  );

  const handleAnalysis = useCallback(
    async (formData) => {
      if (!isAuthenticated) {
        setNotification('Sign in to optimize prompts and view proof.');
        openAuth('register');
        return;
      }
      setLastFormData(formData);
      setIsLoading(true);
      setError(null);
      setNotification('');

      if (useV2Jobs) {
        navigate('/chat');
        await analyzeJob.start(formData, getAuthHeaders());
        if (analyzeJob.error) {
          setIsLoading(false);
        } else {
          setNotification('Analysis queued. Processing now...');
        }
        return;
      }

      try {
        const response = await fetch(`${API_BASE_URL}/v1/optimize`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
          body: JSON.stringify(formData),
        });
        if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
        const result = await response.json();
        applyAnalysisResult(result);
      } catch (err) {
        setError(err.message);
      } finally {
        setIsLoading(false);
      }
    },
    [useV2Jobs, applyAnalysisResult]
  );

  const handleRegenerate = useCallback(() => {
    if (lastFormData) {
      handleAnalysis(lastFormData);
      setNotification('Regenerating based on last prompt.');
    }
  }, [lastFormData, handleAnalysis]);

  const savePromptToLibrary = useCallback(() => {
    if (!analysisResult) return;
    if (!isAuthenticated) {
      setNotification('Sign in to save this chat to your cloud library!');
      openAuth('register');
      return;
    }
    addSavedPrompt({
      id: Date.now(),
      title: analysisResult.analysis.task_type
        ? analysisResult.analysis.task_type.replace('_', ' ')
        : 'Prompt Analysis',
      raw_prompt: analysisResult.raw_prompt,
      best_prompt: analysisResult.best_prompt,
      created_at: new Date().toISOString(),
    });
    setNotification('Saved prompt to library.');
  }, [analysisResult, isAuthenticated]);

  const downloadMarkdown = useCallback(() => {
    if (!analysisResult) return;
    const markdown = `# Optimized Prompt\n\n**Raw Prompt**:\n${analysisResult.raw_prompt}\n\n**Optimized Prompt**:\n${analysisResult.best_prompt}\n\n**Analysis**:\n- Task Type: ${analysisResult.analysis.task_type}\n- Domain: ${analysisResult.analysis.domain}\n- Tone: ${analysisResult.analysis.tone}\n\n**Clarifying Questions**:\n${analysisResult.analysis.clarifying_questions?.map((q) => `- ${q}`).join('\n') || 'None'}`;
    const blob = new Blob([markdown], { type: 'text/markdown' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `prompt-analysis-${Date.now()}.md`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
    setNotification('Exported prompt as Markdown.');
  }, [analysisResult]);

  const copyLivePrompt = useCallback(async () => {
    const text = analyzeJob.streamedPrompt || analysisResult?.best_prompt || '';
    if (!text) {
      setNotification('No optimized prompt is available yet.');
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      setNotification('Optimized prompt copied.');
    } catch {
      setNotification('Copy failed. Please try again.');
    }
  }, [analyzeJob.streamedPrompt, analysisResult]);

  const replaceWithLivePrompt = useCallback(() => {
    const text = analyzeJob.streamedPrompt || analysisResult?.best_prompt || '';
    if (!text) {
      setNotification('No optimized prompt is available yet.');
      return;
    }
    setSelectedPrompt(text);
    navigate('/');
    setNotification('Loaded the optimized prompt into the Analyze view.');
  }, [analyzeJob.streamedPrompt, analysisResult]);

  const editLivePrompt = useCallback(() => {
    const text = analyzeJob.streamedPrompt || analysisResult?.best_prompt || '';
    if (!text) {
      setNotification('No optimized prompt is available yet.');
      return;
    }
    setSelectedPrompt(text);
    navigate('/');
    setNotification('Open the Analyze view to edit the optimized prompt.');
  }, [analyzeJob.streamedPrompt, analysisResult]);

  const handleRefineWithFeedback = useCallback(() => {
    if (!isAuthenticated) {
      setNotification('Refining with AI is a premium feature. Please sign up to use it!');
      openAuth('register');
      return;
    }
    setNotification('Refine with feedback is a premium workflow coming soon.');
  }, [isAuthenticated]);

  const handleSendToABTest = useCallback(async () => {
    if (!isAuthenticated) {
      setNotification('Sign in to create an A/B test lab.');
      openAuth('login');
      return;
    }
    if (!analysisResult?.best_prompt || !analysisResult?.raw_prompt) {
      setNotification('Run an analysis first before creating an A/B test.');
      return;
    }
    try {
      const response = await fetch(`${API_BASE_URL}/ab-tests`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
        body: JSON.stringify({
          name: `Prompt Lab ${new Date().toLocaleDateString()}`,
          variants: [
            { name: 'Refined Prompt', prompt: analysisResult.best_prompt },
            { name: 'Original Prompt', prompt: analysisResult.raw_prompt },
          ],
        }),
      });
      if (!response.ok) throw new Error('Failed to create A/B test');
      setNotification('A/B test lab created successfully.');
      navigate('/ab-test');
    } catch (err) {
      setNotification('Could not create A/B test. Please try again.');
      console.error('A/B test creation failed:', err);
    }
  }, [isAuthenticated, analysisResult]);

  const handleSubmitFeedback = useCallback(
    (feedbackData) => {
      addFeedback({
        id: Date.now(),
        prompt: analysisResult?.best_prompt || '',
        rating: feedbackData.rating,
        comment: feedbackData.comment,
        submitted_at: new Date().toISOString(),
      });
      setNotification('Thank you for your feedback.');
    },
    [analysisResult]
  );

  const handleSelectExpertPrompt = useCallback(
    (prompt) => {
      setSelectedPrompt(prompt);
      navigate('/');
      setNotification('Expert prompt loaded into Analyze view.');
    },
    [navigate]
  );

  const handleApplyTemplate = useCallback(
    (promptText) => {
      setSelectedPrompt(promptText);
      navigate('/');
      setNotification('Loaded saved template into the Analyze view.');
    },
    [navigate]
  );

  const handleSelectPlan = useCallback(
    (planName) => {
      if (!isAuthenticated) {
        setNotification(`Sign in to subscribe to the ${planName} plan!`);
        openAuth('register');
        return;
      }
      setNotification(`Plan selection for ${planName} is coming soon!`);
    },
    [isAuthenticated]
  );

  const handleViewHistoryItem = useCallback(
    (item) => {
      if (!item) return;
      setAnalysisResult(item);
      navigate('/results');
    },
    [navigate]
  );

  const handleRequireLogin = useCallback(() => {
    openAuth('login');
  }, []);

  // â”€â”€ Loading gate â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-indigo-600" />
      </div>
    );
  }

  // â”€â”€ Route definitions â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  return (
    <Routes>
      <Route element={<MainLayout />}>
        {/* Home / Analyze */}
        <Route
          index
          element={
            <HomeView
              analysisResult={analysisResult}
              historyItems={historyItems}
              savedPrompts={savedPrompts}
              darkMode={darkMode}
              onSubmit={handleAnalysis}
              isLoading={isLoading}
              selectedPrompt={selectedPrompt}
              setNotification={setNotification}
              onSelectExpertPrompt={handleSelectExpertPrompt}
              onViewHistoryItem={handleViewHistoryItem}
              previewMode={false}
              onRequireLogin={handleRequireLogin}
            />
          }
        />



        {/* â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ */}
        {/* Authenticated-only routes â€” redirect to / if not signed in */}
        {/* â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ */}
        <Route element={<PrivateRoute />}>
          {/* Streaming chat */}
          <Route
            path="chat"
            element={
              <StreamingContainer
                darkMode={darkMode}
                onSaveToLibrary={savePromptToLibrary}
                onRegenerate={handleRegenerate}
                onExportMarkdown={downloadMarkdown}
                onEditPrompt={editLivePrompt}
                onCopyPrompt={copyLivePrompt}
                onReplacePrompt={replaceWithLivePrompt}
              />
            }
          />

          {/* Results */}
          <Route
            path="results"
            element={
              <Suspense fallback={<PageSpinner />}>
                <ResultsView
                  analysisResult={analysisResult}
                  historyItems={historyItems}
                  savedPrompts={savedPrompts}
                  onRegenerate={handleRegenerate}
                  onRefineWithFeedback={handleRefineWithFeedback}
                  onSaveToLibrary={savePromptToLibrary}
                  onExportMarkdown={downloadMarkdown}
                  onSubmitFeedback={handleSubmitFeedback}
                  onApplyTemplate={handleApplyTemplate}
                  onSendToABTest={handleSendToABTest}
                  previewMode={false}
                  onRequireLogin={handleRequireLogin}
                  onViewHistoryItem={handleViewHistoryItem}
                  darkMode={darkMode}
                />
              </Suspense>
            }
          />

          {/* Analytics */}
          <Route
            path="analytics"
            element={
              <Suspense fallback={<PageSpinner />}>
                <AnalyticsDashboard />
              </Suspense>
            }
          />

          {/* PromptPilot Intelligence Dashboard */}
          <Route
            path="intelligence"
            element={
              <Suspense fallback={<PageSpinner />}>
                <PromptPilotDashboard />
              </Suspense>
            }
          />

          {/* History */}
          <Route
            path="history"
            element={
              <Suspense fallback={<PageSpinner />}>
                <HistoryView
                  historyItems={historyItems}
                  darkMode={darkMode}
                  isAuthenticated={isAuthenticated}
                  onRequireLogin={handleRequireLogin}
                />
              </Suspense>
            }
          />

          {/* Library */}
          <Route
            path="library"
            element={
              <Suspense fallback={<PageSpinner />}>
                <LibraryView
                  expertPrompts={EXPERT_PROMPTS}
                  savedPrompts={savedPrompts}
                  onSelectExpertPrompt={handleSelectExpertPrompt}
                  darkMode={darkMode}
                />
              </Suspense>
            }
          />

          {/* API Keys (BYOK) */}
          <Route
            path="keys"
            element={
              <Suspense fallback={<PageSpinner />}>
                <ByokManager darkMode={darkMode} />
              </Suspense>
            }
          />

          {/* A/B Testing */}
          <Route
            path="ab-test"
            element={
              <Suspense fallback={<PageSpinner />}>
                <ABTestView
                  darkMode={darkMode}
                  isAuthenticated={isAuthenticated}
                  getAuthHeaders={getAuthHeaders}
                  onRequireLogin={handleRequireLogin}
                />
              </Suspense>
            }
          />

          {/* Cognitive Ecosystem Workspace */}
          <Route
            path="workspace"
            element={
              <Suspense fallback={<PageSpinner />}>
                <DashboardView />
              </Suspense>
            }
          />

          {/* NOC Operations Cockpit */}
          <Route
            path="noc"
            element={
              <Suspense fallback={<PageSpinner />}>
                <NocDashboardView />
              </Suspense>
            }
          />

          {/* Cost Futures Engine */}
          <Route
            path="economics"
            element={
              <Suspense fallback={<PageSpinner />}>
                <EconomicsDashboardView />
              </Suspense>
            }
          />

          {/* Digital Twin Simulation Studio */}
          <Route
            path="twin"
            element={
              <Suspense fallback={<PageSpinner />}>
                <SimulationStudioView />
              </Suspense>
            }
          />

          {/* Governance Ledger Viewer */}
          <Route
            path="governance"
            element={
              <Suspense fallback={<PageSpinner />}>
                <GovernanceLedgerView />
              </Suspense>
            }
          />

          {/* AI Operations Copilot */}
          <Route
            path="copilot"
            element={
              <Suspense fallback={<PageSpinner />}>
                <CopilotWorkspaceView />
              </Suspense>
            }
          />

          {/* Agent Swarm Control */}
          <Route
            path="swarms"
            element={
              <Suspense fallback={<PageSpinner />}>
                <AgentSwarmView />
              </Suspense>
            }
          />

          {/* Federation Registry */}
          <Route
            path="federation"
            element={
              <Suspense fallback={<PageSpinner />}>
                <FederationRegistryView />
              </Suspense>
            }
          />

          {/* God Mode */}
          <Route
            path="god-mode"
            element={
              <Suspense fallback={<PageSpinner />}>
                <GodModeView />
              </Suspense>
            }
          />

          {/* Privacy Settings */}
          <Route
            path="settings/privacy"
            element={
              <Suspense fallback={<PageSpinner />}>
                <PrivacySettings getAuthHeaders={getAuthHeaders} />
              </Suspense>
            }
          />
        </Route>
        {/* â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ */}

        {/* Public routes â€” accessible without authentication */}

        {/* Pricing */}
        <Route
          path="pricing"
          element={
            <Suspense fallback={<PageSpinner />}>
              <PricingView onSelectPlan={handleSelectPlan} darkMode={darkMode} />
            </Suspense>
          }
        />

        {/* Console */}
        <Route path="console" element={<ConsolePage />} />

        {/* Clarifying Questions */}
        <Route path="clarifying" element={<ClarifyingPage />} />

        {/* Scorecard */}
        <Route path="scorecard" element={<ScorecardPage />} />

        {/* Legal & Compliance (public â€” no auth needed) */}
        <Route
          path="privacy"
          element={<Suspense fallback={<PageSpinner />}><PrivacyPolicy /></Suspense>}
        />
        <Route
          path="terms"
          element={<Suspense fallback={<PageSpinner />}><TermsOfService /></Suspense>}
        />
        <Route
          path="cookies"
          element={<Suspense fallback={<PageSpinner />}><CookiePolicy /></Suspense>}
        />

        {/* Catch-all â†’ redirect to home */}
        <Route
          path="*"
          element={
            <div className="flex flex-col items-center justify-center py-20 text-center">
              <h2 className="text-3xl font-bold text-slate-900 dark:text-white">404</h2>
              <p className="mt-2 text-slate-500">Page not found</p>
            </div>
          }
        />
      </Route>
    </Routes>
  );
};

// â”€â”€ Root App wrapper â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
function App() {
  return (
    <AuthProvider>
      <AppContent />
      {/* ePrivacy-compliant cookie banner â€” mounts at root so it persists across routes */}
      <CookieBanner />
    </AuthProvider>
  );
}

export default App;

