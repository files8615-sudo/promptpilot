import { create } from 'zustand';
import { getStoredValue, setStoredValue } from './storage';
import { refreshAndGetSession, signIn, signUp, signOut, signInWithGoogle } from './auth';
import { analyzePrompt, syncOfflineHistory } from './api';
import { maybeInjectUiRequirements } from './promptUpgrade';
import { tabsQuery } from './browser';
import { encrypt, decrypt } from './crypto';
import { authBroker, AuthState } from './authBroker';
import { offlineMode } from './offlineMode';
import { eventQueue } from './backpressure';

export const useStore = create((set, get) => ({
  // ── Core State ──────────────────────────────────────────────────────────────
  authFsmState: AuthState.UNAUTHENTICATED,
  isOffline: false,
  authMode: 'login',
  session: null,
  analysisResult: null,
  isBusy: false,
  error: '',
  forceUiRequirements: false,
  globalDisabled: false,
  featureInlineDisabled: false,
  featureSuggestionDisabled: false,
  currentHost: null,
  disabledHosts: [],
  localPromptsCount: 0,
  localPromptsHistory: [],

  // ── Real-Time State (driven by background event client) ──────────────────────
  /** Backend-authoritative ROI metrics from the latest roi.updated event */
  liveROI: null,
  /** Cursor for the latest event applied (persisted in background) */
  liveEventId: null,
  /** 'live' | 'stale' | 'offline' — reflects WS connection quality */
  syncState: 'offline',
  
  // ── Actions ──────────────────────────────────────────────────────────────────
  setAuthMode: (mode) => set({ authMode: mode }),

  /**
   * Apply a batch of events from the backpressure queue atomically.
   * Called by eventQueue.onFlush() — batches prevent render storms.
   * @param {object[]} batch
   */
  applyEventBatch: (batch) => {
    const nextState = {};
    for (const event of batch) {
      const { type, payload, event_id } = event;
      if (type === 'platform_event' && payload?.type === 'roi.updated') {
        const roi = { ...(payload.roi_metrics ?? payload), server_ts: event.server_ts || Date.now() };
        nextState.liveROI        = roi;
        nextState.liveEventId    = event_id ?? null;
        nextState.analysisResult = get().analysisResult
          ? { ...get().analysisResult, roi_metrics: roi }
          : null;
      }
      if (type === 'sync_state') {
        nextState.syncState = payload?.state ?? event.state ?? 'offline';
      }
      if (type === 'session_revoked') {
        nextState.session      = null;
        nextState.authFsmState = AuthState.UNAUTHENTICATED;
      }
    }
    if (Object.keys(nextState).length > 0) set(nextState);
  },

  /**
   * Apply a live ROI update from the background event client.
   * RULE: All values come from backend roi_metrics — never computed here.
   * @param {object} roi_metrics
   * @param {string|null} event_id
   * @param {number|null} server_ts
   */
  applyLiveROI: (roi_metrics, event_id = null, server_ts = null) => {
    const roi = { ...roi_metrics, server_ts: server_ts || Date.now() };
    set({
      liveROI: roi,
      liveEventId: event_id,
      // Merge into the last analysisResult so ROICard always shows latest data
      analysisResult: get().analysisResult
        ? { ...get().analysisResult, roi_metrics: roi }
        : null,
    });
  },

  /** Update the WebSocket sync state displayed in the UI. */
  setSyncState: (state) => set({ syncState: state }),
  
  initializeStore: async () => {
    // ── Wire enterprise subscriptions ──────────────────────────────────────
    authBroker.onStateChange((state) => set({ authFsmState: state }));
    offlineMode.onChange((isActive) => set({ isOffline: isActive }));
    eventQueue.onFlush((batch) => get().applyEventBatch(batch));
    // ── Initialize offline mode ────────────────────────────────────────────
    await offlineMode.load().catch(() => {});

    try {
      const session = await refreshAndGetSession();
      set({ session });
    } catch {
      set({ session: null });
    }

    const loadToggle = async (key, stateKey) => {
      try {
        const value = await getStoredValue(key);
        set({ [stateKey]: Boolean(value) });
      } catch {
        set({ [stateKey]: false });
      }
    };

    await loadToggle('pi_force_ui_requirements', 'forceUiRequirements');
    await loadToggle('pi_global_disabled', 'globalDisabled');
    await loadToggle('pi_feature_inline_disabled', 'featureInlineDisabled');
    await loadToggle('pi_feature_suggestion_disabled', 'featureSuggestionDisabled');

    try {
      const hosts = await getStoredValue('pi_disabled_hosts');
      set({ disabledHosts: Array.isArray(hosts) ? hosts : [] });
    } catch {
      set({ disabledHosts: [] });
    }

    try {
      const tabs = await tabsQuery({ active: true, currentWindow: true });
      if (tabs[0]?.url) {
        try {
          const url = new URL(tabs[0].url);
          if (['http:', 'https:'].includes(url.protocol)) {
            set({ currentHost: url.hostname.replace(/^www\./, '') });
          }
        } catch { /* ignore */ }
      }
    } catch { /* tabs API not available */ }

    try {
      const count = await getStoredValue('pi_local_prompts_count');
      set({ localPromptsCount: Number(count) || 0 });
    } catch { /* ignore */ }

    try {
      const encryptedHistory = await getStoredValue('pi_local_prompts_history');
      if (encryptedHistory && typeof encryptedHistory === 'string') {
        const plain = await decrypt(encryptedHistory);
        const parsed = plain ? JSON.parse(plain) : [];
        set({ localPromptsHistory: Array.isArray(parsed) ? parsed : [] });
      } else {
        set({ localPromptsHistory: [] });
      }
    } catch { /* ignore */ }
  },

  handleAuthSubmit: async ({ email, password }) => {
    set({ isBusy: true, error: '' });
    const { authMode, localPromptsHistory } = get();
    try {
      const activeSession = authMode === 'login' 
        ? await signIn(email.trim(), password) 
        : await signUp(email.trim(), password);
      
      set({ session: activeSession });
      
      if (localPromptsHistory.length > 0) {
        await syncOfflineHistory(localPromptsHistory, activeSession?.access_token);
        set({ localPromptsHistory: [], localPromptsCount: 0 });
        await setStoredValue('pi_local_prompts_history', []);
        await setStoredValue('pi_local_prompts_count', 0);
      }
    } catch (error) {
      set({ error: error.message || 'Authentication failed' });
    } finally {
      set({ isBusy: false });
    }
  },

  handleGoogleAuthSubmit: async () => {
    set({ isBusy: true, error: '' });
    const { localPromptsHistory } = get();
    try {
      const activeSession = await signInWithGoogle();
      
      set({ session: activeSession });
      
      if (localPromptsHistory.length > 0) {
        await syncOfflineHistory(localPromptsHistory, activeSession?.access_token);
        set({ localPromptsHistory: [], localPromptsCount: 0 });
        await setStoredValue('pi_local_prompts_history', []);
        await setStoredValue('pi_local_prompts_count', 0);
      }
    } catch (error) {
      set({ error: error.message || 'Google Authentication failed' });
    } finally {
      set({ isBusy: false });
    }
  },

  handleAnalyze: async (formData) => {
    set({ isBusy: true, error: '' });
    
    let session = await refreshAndGetSession();
    set({ session });

    const { forceUiRequirements, localPromptsCount, localPromptsHistory } = get();
    
    try {
      const upgradedPrompt = maybeInjectUiRequirements(formData.raw_prompt, forceUiRequirements);
      const payload = {
        ...formData,
        raw_prompt: upgradedPrompt,
        force_ui_requirements: forceUiRequirements
      };
      
      let result;
      try {
        result = await analyzePrompt(payload, session?.access_token);
      } catch (err) {
        // Reactive retry on 401 if we had a session
        if (err.message.includes('401') && session) {
          session = await refreshAndGetSession();
          set({ session });
          if (session) {
            result = await analyzePrompt(payload, session?.access_token);
          } else {
            throw err;
          }
        } else {
          throw err;
        }
      }

      set({ analysisResult: result });
      
      if (!session) {
        const newCount = localPromptsCount + 1;
        const newHistory = [...localPromptsHistory, { ...payload, result }];
        set({ localPromptsCount: newCount, localPromptsHistory: newHistory });
        await setStoredValue('pi_local_prompts_count', newCount);
        // Encrypt prompt history before persisting
        const encryptedHistory = await encrypt(JSON.stringify(newHistory));
        await setStoredValue('pi_local_prompts_history', encryptedHistory);
      }
    } catch (error) {
      set({ error: error.message || 'Analysis failed' });
    } finally {
      set({ isBusy: false });
    }
  },

  handleLogout: async () => {
    await signOut();
    set({ session: null, analysisResult: null });
  },

  toggleSetting: async (key, stateKey, value) => {
    set({ [stateKey]: value });
    await setStoredValue(key, value);
  },

  handleToggleCurrentHost: async (value) => {
    const { currentHost, disabledHosts } = get();
    if (!currentHost) return;
    
    let nextHosts = [...disabledHosts];
    if (value) {
      if (!nextHosts.includes(currentHost)) nextHosts.push(currentHost);
    } else {
      nextHosts = nextHosts.filter(h => h !== currentHost);
    }
    
    set({ disabledHosts: nextHosts });
    await setStoredValue('pi_disabled_hosts', nextHosts);
  }
}));
