import React, { memo } from "react";
import AnalysisPanel from "./AnalysisPanel";
import PromptBuilder from "./PromptBuilder";
import VariantsPanel from "./VariantsPanel";
import ScorePanel from "./ScorePanel";
import { useStreamingStore } from "../../store/streamingStore";

const StreamingContainer = memo(function StreamingContainer({ darkMode, onSaveToLibrary, onRegenerate, onExportMarkdown, onEditPrompt, onCopyPrompt, onReplacePrompt }) {
  const {
    analysisText,
    analysisSnapshot,
    systemNotice,
    trustMode,
    connectionState,
    lastEventId,
    promptDraft,
    optimizedPrompt,
    variants,
    scores,
    diffSource,
    result,
    partialResultAvailable,
  } = useStreamingStore();

  return (
    <div className={`space-y-6 ${darkMode ? "text-white" : "text-slate-900"}`}>
      <AnalysisPanel
        analysisText={analysisText}
        analysisSnapshot={analysisSnapshot}
        systemNotice={systemNotice}
        trustMode={trustMode}
        connectionState={connectionState}
        lastEventId={lastEventId}
      />

      <PromptBuilder
        originalPrompt={diffSource}
        optimizedPrompt={optimizedPrompt || promptDraft}
        isStreaming={connectionState === "connecting" || connectionState === "streaming"}
        onCopy={onCopyPrompt}
        onReplace={onReplacePrompt}
        onEdit={onEditPrompt}
      />

      <div className="grid gap-6 xl:grid-cols-2">
        <VariantsPanel variants={variants} />
        <ScorePanel
          result={result || (partialResultAvailable ? { analysis: analysisSnapshot } : null)}
          scores={scores}
          onSaveToLibrary={onSaveToLibrary}
          onRegenerate={onRegenerate}
          onExportMarkdown={onExportMarkdown}
        />
      </div>
    </div>
  );
});

export default StreamingContainer;
