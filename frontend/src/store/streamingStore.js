import { create } from "zustand";

const initialState = {
  jobId: null,
  connectionState: "idle",
  systemNotice: "",
  trustMode: "stable",
  lastEventId: -1,
  analysisText: "",
  analysisSnapshot: null,
  promptDraft: "",
  optimizedPrompt: "",
  variants: [],
  scores: [],
  diffSource: "",
  diffTarget: "",
  partialResultAvailable: false,
  result: null,
  streamError: null,
};

export const useStreamingStore = create((set) => ({
  ...initialState,
  resetStream: (jobId, originalPrompt = "") => set({
    ...initialState,
    jobId,
    diffSource: originalPrompt,
    systemNotice: "Analyzing...",
    connectionState: "connecting",
  }),
  setConnectionState: (connectionState) => set({ connectionState }),
  setSystemNotice: (systemNotice) => set({ systemNotice }),
  setTrustMode: (trustMode) => set({ trustMode }),
  setLastEventId: (lastEventId) => set({ lastEventId }),
  setAnalysisSnapshot: (analysisSnapshot) => set({ analysisSnapshot }),
  appendAnalysisText: (delta) => set((state) => ({ analysisText: `${state.analysisText}${delta || ""}` })),
  setAnalysisText: (analysisText) => set({ analysisText }),
  appendPromptDelta: (delta) => set((state) => {
    const nextPrompt = `${state.promptDraft}${delta || ""}`;
    return {
      promptDraft: nextPrompt,
      optimizedPrompt: nextPrompt,
      partialResultAvailable: Boolean(nextPrompt),
      diffTarget: nextPrompt,
    };
  }),
  setOptimizedPrompt: (optimizedPrompt) => set({ optimizedPrompt, promptDraft: optimizedPrompt, diffTarget: optimizedPrompt, partialResultAvailable: Boolean(optimizedPrompt) }),
  setVariants: (variants) => set({ variants: Array.isArray(variants) ? variants : [] }),
  setScores: (scores) => set({ scores: Array.isArray(scores) ? scores : [] }),
  setDiffSource: (diffSource) => set({ diffSource }),
  setDiffTarget: (diffTarget) => set({ diffTarget }),
  setResult: (result) => set({ result, partialResultAvailable: Boolean(result) }),
  setStreamError: (streamError) => set({ streamError }),
  markPartialAvailable: () => set({ partialResultAvailable: true }),
}));
