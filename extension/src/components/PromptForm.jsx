import { useState } from "react";

const defaultForm = {
  raw_prompt: "",
  audience: "",
  output_format: "",
  tone: "",
  model_provider: "groq",
  model_name: "llama3-8b-8192",
};

export default function PromptForm({
  busy, onSubmit, forceUiRequirements, onToggleForceUiRequirements,
}) {
  const [formData, setFormData] = useState(defaultForm);
  const [advancedOpen, setAdvancedOpen] = useState(false);

  function handleSubmit(event) {
    event.preventDefault();
    onSubmit(formData);
  }

  function update(field) {
    return (e) => setFormData((prev) => ({ ...prev, [field]: e.target.value }));
  }

  return (
    <form className="card" onSubmit={handleSubmit}>
      <h2>Analyze Prompt</h2>

      <textarea
        placeholder="Describe the result you need…"
        value={formData.raw_prompt}
        onChange={update("raw_prompt")}
        required
      />

      {/* Advanced section */}
      <button
        type="button"
        className="advanced-toggle"
        onClick={() => setAdvancedOpen((prev) => !prev)}
      >
        <span
          className={`advanced-toggle-arrow${advancedOpen ? " advanced-toggle-arrow--open" : ""}`}
        >
          ▶
        </span>
        Advanced options
      </button>

      {advancedOpen && (
        <div style={{ display: "flex", flexDirection: "column", gap: "8px" }} className="animate-in">
          {/* Force UI requirements toggle inside Advanced drawer */}
          <label className="toggle-row" style={{ cursor: "pointer", margin: "4px 0" }}>
            <input
              type="checkbox"
              checked={forceUiRequirements}
              onChange={(e) => onToggleForceUiRequirements(e.target.checked)}
            />
            <span style={{ fontSize: "11px" }}>Force 10/10 UI requirements</span>
          </label>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px" }}>
            <input type="text" placeholder="Audience" value={formData.audience} onChange={update("audience")} />
            <input type="text" placeholder="Tone" value={formData.tone} onChange={update("tone")} />
          </div>
          <input type="text" placeholder="Output format" value={formData.output_format} onChange={update("output_format")} />
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px" }}>
            <select value={formData.model_provider} onChange={update("model_provider")}>
              <option value="groq">Groq</option>
              <option value="openai">OpenAI</option>
              <option value="claude">Claude</option>
              <option value="gemini">Gemini</option>
              <option value="ollama">Ollama</option>
            </select>
            <input type="text" placeholder="Model name" value={formData.model_name} onChange={update("model_name")} />
          </div>
        </div>
      )}

      <button type="submit" disabled={busy}>
        {busy ? (
          <><span className="spinner" />Analyzing…</>
        ) : (
          "✨ Analyze"
        )}
      </button>
    </form>
  );
}
