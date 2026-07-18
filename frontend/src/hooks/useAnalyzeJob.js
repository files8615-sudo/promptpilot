import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { enqueueAnalyzeJob, getAnalyzeJobStatus } from "../lib/jobsApi";
import { API_BASE_URL } from "../config";
import { getSseBackoffDelay, readSseEvents } from "../lib/sseClient";
import { useStreamingStore } from "../store/streamingStore";

const TERMINAL_STATES = new Set(["completed", "failed", "unknown"]);
const FLUSH_INTERVAL_MS = 40;

function buildIdempotencyKey(payload = {}) {
  const base = JSON.stringify({
    raw_prompt: payload.raw_prompt || "",
    target_mode: payload.target_mode || "auto",
    model_name: payload.model_name || "",
    enable_optimization: Boolean(payload.enable_optimization),
  });
  const rand = typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
  return `web-${rand}-${base.length}`;
}

function toAnalysisSnapshot(payload = {}) {
  const analysis = payload.analysis || payload || {};
  return {
    task_type: analysis.task_type || analysis.taskType || "unknown",
    domain: analysis.domain || "",
    tone: analysis.tone || "",
    output_format: analysis.output_format || analysis.outputFormat || "",
    missing_fields: analysis.missing_fields || analysis.missingFields || [],
    scorecards: analysis.scorecards || payload.scorecards || [],
    clarifying_questions: analysis.clarifying_questions || analysis.clarifyingQuestions || [],
    complexity_level: analysis.complexity_level || analysis.complexityLevel || "",
    suggested_mode: analysis.suggested_mode || analysis.suggestedMode || "",
    level_label: analysis.level_label || analysis.levelLabel || "",
    level_badge: analysis.level_badge || analysis.levelBadge || "",
  };
}

function buildFinalResult(payload = {}, fallbackJobId) {
  const finalPayload = payload.result || payload;
  const analysis = finalPayload.analysis || payload.analysis || {};
  return {
    id: finalPayload.id || fallbackJobId,
    raw_prompt: finalPayload.raw_prompt || payload.raw_prompt || "",
    best_prompt: finalPayload.best_prompt || finalPayload.optimized_prompt || payload.best_prompt || "",
    variants: finalPayload.variants || payload.variants || [],
    scorecards: finalPayload.scorecards || payload.scorecards || [],
    optimization_data: finalPayload.optimization_data || payload.optimization_data || null,
    debugger_report: finalPayload.debugger_report || payload.debugger_report || null,
    cost_estimate: finalPayload.cost_estimate || payload.cost_estimate || null,
    model_info: finalPayload.model_info || payload.model_info || null,
    ab_test: finalPayload.ab_test || payload.ab_test || null,
    scoring_engine: finalPayload.scoring_engine || payload.scoring_engine || null,
    ai_evaluation: finalPayload.ai_evaluation || payload.ai_evaluation || null,
    compression_report: finalPayload.compression_report || payload.compression_report || null,
    predictability_report: finalPayload.predictability_report || payload.predictability_report || null,
    auto_fix_report: finalPayload.auto_fix_report || payload.auto_fix_report || null,
    roi_metrics: finalPayload.roi_metrics || payload.roi_metrics || null,
    roi_audit: finalPayload.roi_audit || payload.roi_audit || null,
    workflow_profile: finalPayload.workflow_profile || payload.workflow_profile || null,
    deployment_mode: finalPayload.deployment_mode || payload.deployment_mode || "optimized",
    trust_assurance: finalPayload.trust_assurance || payload.trust_assurance || null,
    result: finalPayload.result || payload.result || null,
    roi: finalPayload.roi || payload.roi || null,
    confidence: finalPayload.confidence || payload.confidence || null,
    regression: finalPayload.regression || payload.regression || null,
    deployment: finalPayload.deployment || payload.deployment || null,
    workflow: finalPayload.workflow || payload.workflow || null,
    report: finalPayload.report || payload.report || null,
    analysis: toAnalysisSnapshot(finalPayload.analysis || payload.analysis || analysis),
    created_at: finalPayload.created_at || payload.created_at || new Date().toISOString(),
  };
}

function isTransientSseError(error) {
  const message = String(error?.message || error || "").toLowerCase();
  return (
    message.includes("network") ||
    message.includes("fetch") ||
    message.includes("aborted") ||
    message.includes("timed out") ||
    message.includes("disconnect") ||
    message.includes("connection") ||
    message.includes("stream failed")
  );
}

function formatStreamNotice(attempt, reason, partialAvailable) {
  if (reason === "gap") {
    return "Stream gap detected. Replaying missing events...";
  }
  if (reason === "replay-mismatch") {
    return "Replay mismatch detected. Performing a full resync...";
  }
  if (partialAvailable && attempt >= 1) {
    return "Partial result available. Retrying with fallback model path...";
  }
  if (attempt >= 1) {
    return "System under load -> fast mode";
  }
  return "Analyzing...";
}

export function useAnalyzeJob({ authHeaders = {} } = {}) {
  const queryClient = useQueryClient();
  const [isRunning, setIsRunning] = useState(false);
  const [job, setJob] = useState(null);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [analysisEvent, setAnalysisEvent] = useState(null);

  // Individual selectors for stable action references
  const appendAnalysisText = useStreamingStore(s => s.appendAnalysisText);
  const appendPromptDelta = useStreamingStore(s => s.appendPromptDelta);
  const setConnectionState = useStreamingStore(s => s.setConnectionState);
  const setLastEventId = useStreamingStore(s => s.setLastEventId);
  const setAnalysisSnapshot = useStreamingStore(s => s.setAnalysisSnapshot);
  const setSystemNotice = useStreamingStore(s => s.setSystemNotice);
  const setTrustMode = useStreamingStore(s => s.setTrustMode);
  const setResultInStore = useStreamingStore(s => s.setResult);
  const setOptimizedPrompt = useStreamingStore(s => s.setOptimizedPrompt);
  const setStreamError = useStreamingStore(s => s.setStreamError);
  const markPartialAvailableInStore = useStreamingStore(s => s.markPartialAvailable);
  const setVariants = useStreamingStore(s => s.setVariants);
  const setScores = useStreamingStore(s => s.setScores);
  const resetStream = useStreamingStore(s => s.resetStream);
  const setDiffSource = useStreamingStore(s => s.setDiffSource);

  // Pick only necessary state for reactivity
  const storeConnectionState = useStreamingStore(s => s.connectionState);
  const storeSystemNotice = useStreamingStore(s => s.systemNotice);
  const storeTrustMode = useStreamingStore(s => s.trustMode);
  const storeLastEventId = useStreamingStore(s => s.lastEventId);
  const storeAnalysisText = useStreamingStore(s => s.analysisText);
  const storeAnalysisSnapshot = useStreamingStore(s => s.analysisSnapshot);
  const storePromptDraft = useStreamingStore(s => s.promptDraft);
  const storeOptimizedPrompt = useStreamingStore(s => s.optimizedPrompt);
  const storeVariants = useStreamingStore(s => s.variants);
  const storeScores = useStreamingStore(s => s.scores);
  const storePartialAvailable = useStreamingStore(s => s.partialResultAvailable);

  const jobIdRef = useRef(null);
  const abortControllerRef = useRef(null);
  const flushTimerRef = useRef(null);
  const promptBufferRef = useRef("");
  const analysisBufferRef = useRef("");
  const lastEventIdRef = useRef(-1);
  const reconnectAttemptRef = useRef(0);
  const stopRequestedRef = useRef(false);
  const activeHeadersRef = useRef(authHeaders);
  const completionSeenRef = useRef(false);
  const transientErrorRef = useRef(false);
  const partialAvailableRef = useRef(false);

  useEffect(() => {
    activeHeadersRef.current = authHeaders;
  }, [authHeaders]);

  const enqueueMutation = useMutation({
    mutationFn: ({ payload, idempotencyKey }) => enqueueAnalyzeJob(payload, activeHeadersRef.current, idempotencyKey),
  });

  const flushBuffers = useCallback(() => {
    if (analysisBufferRef.current) {
      const text = analysisBufferRef.current;
      analysisBufferRef.current = "";
      appendAnalysisText(text);
    }
    if (promptBufferRef.current) {
      const text = promptBufferRef.current;
      promptBufferRef.current = "";
      appendPromptDelta(text);
      partialAvailableRef.current = true;
    }
    if (flushTimerRef.current) {
      clearTimeout(flushTimerRef.current);
      flushTimerRef.current = null;
    }
  }, [appendAnalysisText, appendPromptDelta]);

  const scheduleFlush = useCallback(() => {
    if (flushTimerRef.current) return;
    flushTimerRef.current = setTimeout(() => {
      flushBuffers();
    }, FLUSH_INTERVAL_MS);
  }, [flushBuffers]);

  const stopPolling = useCallback(() => {
    stopRequestedRef.current = true;
    if (flushTimerRef.current) {
      clearTimeout(flushTimerRef.current);
      flushTimerRef.current = null;
    }
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    setConnectionState("idle");
  }, [setConnectionState]);

  const resyncFromServer = useCallback(async (jobId) => {
    const status = await getAnalyzeJobStatus(jobId, activeHeadersRef.current);
    queryClient.setQueryData(["analyze-job", jobId], status);
    setJob(status);
    if (status.status === "completed" && status.result) {
      const finalResult = buildFinalResult(status.result, jobId);
      setResult(finalResult);
      setResultInStore(finalResult);
      setOptimizedPrompt(finalResult.best_prompt || "");
      setAnalysisSnapshot(finalResult.analysis);
      setConnectionState("completed");
      setSystemNotice("Partial result available");
      completionSeenRef.current = true;
      setIsRunning(false);
      return true;
    }
    return false;
  }, [queryClient, setAnalysisSnapshot, setConnectionState, setOptimizedPrompt, setResultInStore, setSystemNotice]);

  const handleEvent = useCallback((jobId, event, context) => {
    const payload = event.payload || {};
    const eventId = Number(event.id ?? payload.event_id ?? payload.eventId ?? -1);
    const isNumericEventId = Number.isFinite(eventId) && eventId >= 0;

    if (isNumericEventId) {
      if (eventId <= lastEventIdRef.current) {
        return { action: "ignore" };
      }
      if (context.expectReplayFirstEvent && eventId !== lastEventIdRef.current + 1) {
        return { action: "replay-mismatch" };
      }
      if (lastEventIdRef.current >= 0 && eventId > lastEventIdRef.current + 1 && !context.expectReplayFirstEvent) {
        return { action: "gap" };
      }
      lastEventIdRef.current = eventId;
      setLastEventId(eventId);
    }

    if (event.type === "analysis" || payload.type === "analysis") {
      const snapshot = toAnalysisSnapshot(payload.analysis || payload);
      setAnalysisEvent(snapshot);
      setAnalysisSnapshot(snapshot);
      setConnectionState("streaming");
      setSystemNotice(formatStreamNotice(reconnectAttemptRef.current, "", partialAvailableRef.current));
      setJob((prev) => ({ ...(prev || {}), job_id: jobId, status: "running", analysis: snapshot }));
      queryClient.setQueryData(["analyze-job", jobId], (prev) => ({ ...(prev || {}), job_id: jobId, status: "running", analysis: snapshot }));
      return { action: "continue" };
    }

    if (event.type === "chunk" || payload.type === "chunk") {
      const delta = String(payload.delta || payload.text || payload.chunk || payload.content || "");
      if (delta) {
        promptBufferRef.current += delta;
        partialAvailableRef.current = true;
        markPartialAvailableInStore();
        scheduleFlush();
      }
      if (payload.analysis_delta) {
        analysisBufferRef.current += String(payload.analysis_delta);
        scheduleFlush();
      }
      return { action: "continue" };
    }

    if (event.type === "done" || payload.type === "done" || payload.status === "completed") {
      flushBuffers();
      const finalResult = buildFinalResult(payload, jobId);
      completionSeenRef.current = true;
      setResultInStore(finalResult);
      setOptimizedPrompt(finalResult.best_prompt || promptBufferRef.current || "");
      setVariants(finalResult.variants || []);
      setScores(finalResult.scorecards || []);
      setAnalysisSnapshot(finalResult.analysis);
      setConnectionState("completed");
      setTrustMode("stable");
      setSystemNotice(partialAvailableRef.current ? "Partial result available" : "Analysis completed");
      setJob({ job_id: jobId, status: "completed", result: finalResult });
      setResult(finalResult);
      queryClient.setQueryData(["analyze-job", jobId], { job_id: jobId, status: "completed", result: finalResult });
      return { action: "done" };
    }

    if (event.type === "error" || payload.type === "error" || payload.status === "failed") {
      flushBuffers();
      const message = String(payload.message || payload.error || payload.detail || "Streaming failed");
      const finalError = new Error(message);
      if (/quota/i.test(message)) {
        finalError.isQuotaExceeded = true;
      }
      setStreamError(message);
      setConnectionState(partialAvailableRef.current ? "partial" : "error");
      setTrustMode(partialAvailableRef.current ? "degraded" : "stable");
      setSystemNotice(partialAvailableRef.current ? "Partial result available" : message);
      setError(finalError.message);
      setIsRunning(false);
      setJob({ job_id: jobId, status: "failed", error: finalError.message });
      queryClient.setQueryData(["analyze-job", jobId], { job_id: jobId, status: "failed", error: finalError.message });
      return { action: "error", error: finalError };
    }

    if (payload.status === "running" || payload.status === "queued") {
      setConnectionState("streaming");
      setJob((prev) => ({ ...(prev || {}), job_id: jobId, status: payload.status }));
      queryClient.setQueryData(["analyze-job", jobId], (prev) => ({ ...(prev || {}), job_id: jobId, status: payload.status }));
      return { action: "continue" };
    }

    return { action: "continue" };
  }, [flushBuffers, markPartialAvailableInStore, queryClient, scheduleFlush, setAnalysisSnapshot, setConnectionState, setLastEventId, setOptimizedPrompt, setResultInStore, setScores, setStreamError, setSystemNotice, setTrustMode, setVariants]);

  const startStream = useCallback(async (jobId) => {
    let attempt = 0;
    let resumeEventId = lastEventIdRef.current;

    while (!stopRequestedRef.current && !completionSeenRef.current) {
      reconnectAttemptRef.current = attempt;
      const controller = new AbortController();
      abortControllerRef.current = controller;
      const headers = {
        ...activeHeadersRef.current,
      };
      if (resumeEventId >= 0) {
        headers["Last-Event-ID"] = String(resumeEventId);
      }

      setConnectionState(attempt === 0 ? "connecting" : "reconnecting");
      setSystemNotice(formatStreamNotice(attempt, resumeEventId >= 0 ? "replay" : "", partialAvailableRef.current));
      setTrustMode(attempt > 1 ? "degraded" : "stable");

      let expectReplayFirstEvent = resumeEventId >= 0;
      let encounteredTerminal = false;

      try {
        for await (const event of readSseEvents(`${API_BASE_URL}/api/v2/jobs/${jobId}/events`, { headers, signal: controller.signal })) {
          const outcome = handleEvent(jobId, event, { expectReplayFirstEvent });
          expectReplayFirstEvent = false;

          if (outcome.action === "ignore" || outcome.action === "continue") {
            continue;
          }

          if (outcome.action === "done") {
            encounteredTerminal = true;
            break;
          }

          if (outcome.action === "error") {
            encounteredTerminal = true;
            throw outcome.error;
          }

          if (outcome.action === "gap") {
            flushBuffers();
            setSystemNotice("Stream gap detected. Replaying missing events...");
            setConnectionState("reconnecting");
            resumeEventId = lastEventIdRef.current;
            throw new Error("Event gap detected");
          }

          if (outcome.action === "replay-mismatch") {
            flushBuffers();
            setSystemNotice("Replay mismatch detected. Performing a full resync...");
            const resynced = await resyncFromServer(jobId);
            if (resynced) {
              encounteredTerminal = true;
              break;
            }
            lastEventIdRef.current = -1;
            resumeEventId = -1;
            throw new Error("Replay mismatch");
          }
        }

        if (encounteredTerminal || completionSeenRef.current || stopRequestedRef.current) {
          break;
        }

        if (!completionSeenRef.current) {
          throw new Error("Stream closed before completion");
        }
      } catch (streamError) {
        if (completionSeenRef.current || stopRequestedRef.current) {
          break;
        }

        if (String(streamError?.message || streamError) === "Event gap detected") {
          resumeEventId = lastEventIdRef.current;
          attempt += 1;
          continue;
        }

        if (String(streamError?.message || streamError) === "Replay mismatch") {
          resumeEventId = -1;
          attempt += 1;
          continue;
        }

        transientErrorRef.current = isTransientSseError(streamError);
        if (transientErrorRef.current && attempt < 5) {
          setSystemNotice(formatStreamNotice(attempt + 1, "retry", partialAvailableRef.current));
          await new Promise((resolve) => setTimeout(resolve, getSseBackoffDelay(attempt)));
          resumeEventId = lastEventIdRef.current;
          attempt += 1;
          continue;
        }

        if (partialAvailableRef.current) {
          setSystemNotice("Partial result available");
          setTrustMode("degraded");
          setConnectionState("partial");
          setError("Partial result available");
        } else {
          const message = String(streamError?.message || streamError || "Unable to connect stream");
          setStreamError(message);
          setConnectionState("error");
          setSystemNotice(message);
          setError(message);
        }
        break;
      }
    }

    flushBuffers();
    if (!completionSeenRef.current && !stopRequestedRef.current) {
      const currentStatus = await getAnalyzeJobStatus(jobId, activeHeadersRef.current).catch(() => null);
      if (currentStatus) {
        queryClient.setQueryData(["analyze-job", jobId], currentStatus);
        setJob(currentStatus);
        if (currentStatus.status === "completed" && currentStatus.result) {
          const finalResult = buildFinalResult(currentStatus.result, jobId);
          setResult(finalResult);
          setResultInStore(finalResult);
          setOptimizedPrompt(finalResult.best_prompt || "");
          setAnalysisSnapshot(finalResult.analysis);
        } else if (TERMINAL_STATES.has(currentStatus.status) && currentStatus.error) {
          setError(currentStatus.error);
          setStreamError(currentStatus.error);
        }
      }
    }

    setIsRunning(false);
    // Since we picked connectionState individually above, we must handle its update carefully.
    // For the cleanup/end logic, we rely on the stable setter.
  }, [flushBuffers, handleEvent, queryClient, resyncFromServer, setConnectionState, setOptimizedPrompt, setResultInStore, setStreamError, setSystemNotice, setTrustMode, setAnalysisSnapshot]);

  const start = useCallback(async (payload, authHeadersOverride) => {
    stopPolling();
    stopRequestedRef.current = false;
    completionSeenRef.current = false;
    transientErrorRef.current = false;
    partialAvailableRef.current = false;
    reconnectAttemptRef.current = 0;
    lastEventIdRef.current = -1;
    promptBufferRef.current = "";
    analysisBufferRef.current = "";
    jobIdRef.current = null;
    setError(null);
    setResult(null);
    setJob(null);
    setAnalysisEvent(null);
    setIsRunning(true);

    const effectiveHeaders = authHeadersOverride || authHeaders;
    activeHeadersRef.current = effectiveHeaders;

    resetStream(null, payload?.raw_prompt || "");
    setSystemNotice("Analyzing...");
    setTrustMode("stable");
    setConnectionState("connecting");

    try {
      const idempotencyKey = buildIdempotencyKey(payload);
      const accepted = await enqueueMutation.mutateAsync({ payload, idempotencyKey });
      jobIdRef.current = accepted.job_id;
      setJob(accepted);
      queryClient.setQueryData(["analyze-job", accepted.job_id], accepted);
      resetStream(accepted.job_id, payload?.raw_prompt || "");
      setConnectionState("connecting");
      setSystemNotice("Analyzing...");
      setDiffSource(payload?.raw_prompt || "");
      await startStream(accepted.job_id);
    } catch (streamStartError) {
      const message = String(streamStartError?.message || streamStartError || "Unable to enqueue job");
      setIsRunning(false);
      setError(message);
      setStreamError(message);
      setConnectionState("error");
      setSystemNotice(message);
    }
  }, [authHeaders, enqueueMutation, queryClient, resetStream, setConnectionState, setDiffSource, setStreamError, setSystemNotice, setTrustMode, startStream, stopPolling]);

  useEffect(() => {
    return () => {
      stopPolling();
    };
  }, [stopPolling]);

  // Memoize the return object to prevent unnecessary re-renders in AppContent
  return useMemo(() => ({
    start,
    stopPolling,
    isRunning,
    job,
    result,
    error,
    streamedPrompt: storeOptimizedPrompt,
    analysisEvent,
    streamState: {
      connectionState: storeConnectionState,
      systemNotice: storeSystemNotice,
      trustMode: storeTrustMode,
      lastEventId: storeLastEventId,
      analysisText: storeAnalysisText,
      analysisSnapshot: storeAnalysisSnapshot,
      promptDraft: storePromptDraft,
      optimizedPrompt: storeOptimizedPrompt,
      variants: storeVariants,
      scores: storeScores,
      partialResultAvailable: storePartialAvailable,
    },
  }), [
    start,
    stopPolling,
    isRunning,
    job,
    result,
    error,
    storeOptimizedPrompt,
    analysisEvent,
    storeConnectionState,
    storeSystemNotice,
    storeTrustMode,
    storeLastEventId,
    storeAnalysisText,
    storeAnalysisSnapshot,
    storePromptDraft,
    storeVariants,
    storeScores,
    storePartialAvailable
  ]);
}
