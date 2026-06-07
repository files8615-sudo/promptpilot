import { useState } from "react";
import ROICard from "./ROICard";

function toPreview(result) {
  const scorecard = Array.isArray(result.scorecards) ? result.scorecards[0] : null;
  return {
    bestPrompt:  result.best_prompt || result.optimized_prompt || "",
    taskType:    result.analysis?.task_type || "unknown",
    score:       scorecard?.total_score ?? "n/a",
    tokensSaved: result.tokens_saved ?? 0,
    model:       result.selected_model || result.model_info?.model || "",
  };
}

export default function AnalysisResult({ result }) {
  const p = toPreview(result);
  const [detailsOpen, setDetailsOpen] = useState(false);

  return (
    <section className="card animate-in" data-testid="analysis-result">
      <h2>Result</h2>

      <div className="result-meta">
        <div className="result-meta-item">
          <div className="result-meta-item__label">Task</div>
          <div className="result-meta-item__value" style={{ fontSize: "12px", textTransform: "capitalize" }}>
            {p.taskType}
          </div>
        </div>

        <div className="result-meta-item result-meta-item--accent">
          <div className="result-meta-item__label">Score</div>
          <div className="result-meta-item__value">{p.score}<span style={{ fontSize: "10px", color: "#64748b" }}>/10</span></div>
        </div>

        <div className="result-meta-item">
          <div className="result-meta-item__label">Tokens Saved</div>
          <div className="result-meta-item__value" data-testid="tokens-saved">
            {Number(p.tokensSaved).toLocaleString()}
          </div>
        </div>

        {p.model && (
          <div className="result-meta-item">
            <div className="result-meta-item__label">Model</div>
            <div className="result-meta-item__value" style={{ fontSize: "11px", wordBreak: "break-all" }}>
              {p.model}
            </div>
          </div>
        )}
      </div>

      {p.bestPrompt && (
        <div>
          <div className="result-prompt-label">Optimized Prompt</div>
          <div className="result-prompt-box">{p.bestPrompt}</div>
        </div>
      )}

      <button
        type="button"
        className="advanced-toggle"
        onClick={() => setDetailsOpen((prev) => !prev)}
        style={{ marginTop: "12px", width: "100%", textAlign: "left", display: "flex", alignItems: "center", gap: "6px" }}
      >
        <span
          className={`advanced-toggle-arrow${detailsOpen ? " advanced-toggle-arrow--open" : ""}`}
        >
          ▶
        </span>
        Show Advanced Analytics & ROI
      </button>

      {detailsOpen && (
        <div className="animate-in" style={{ marginTop: "12px" }}>
          <ROICard roi_metrics={result.roi_metrics} source="browser" />
        </div>
      )}
    </section>
  );
}
