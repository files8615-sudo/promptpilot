import { useState, useEffect, useCallback } from "react";
import { getTemplates, CATEGORIES, BUILTIN_TEMPLATES, createTemplate, deleteTemplate, duplicateTemplate } from "../content/templates";

function TemplateCard({ tpl, onUse, onDuplicate, onDelete }) {
  const [copied, setCopied] = useState(false);

  const handleUse = async () => {
    try {
      await navigator.clipboard.writeText(tpl.template);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
      if (onUse) onUse(tpl);
    } catch { /* ignore */ }
  };

  return (
    <div className="pp-tpl-card" role="article">
      <div className="pp-tpl-card-header">
        <span className="pp-tpl-icon" aria-hidden="true">{tpl.icon}</span>
        <div className="pp-tpl-meta">
          <div className="pp-tpl-title">{tpl.title}</div>
          <div className="pp-tpl-desc">{tpl.description}</div>
        </div>
        {tpl.isUserCreated && (
          <span className="pp-chip pp-chip--user">Custom</span>
        )}
      </div>
      <div className="pp-tpl-preview">{tpl.template.slice(0, 100).replace(/\n/g, " ")}…</div>
      <div className="pp-tpl-actions">
        <button className="pp-tpl-btn pp-tpl-btn--primary" onClick={handleUse} aria-label={`Copy ${tpl.title} template`}>
          {copied ? "✓ Copied!" : "📋 Use Template"}
        </button>
        <button className="pp-tpl-btn" onClick={() => onDuplicate(tpl.id)} title="Duplicate" aria-label={`Duplicate ${tpl.title}`}>⧉</button>
        {tpl.isUserCreated && (
          <button className="pp-tpl-btn pp-tpl-btn--danger" onClick={() => onDelete(tpl.id)} title="Delete" aria-label={`Delete ${tpl.title}`}>🗑</button>
        )}
      </div>
    </div>
  );
}

function CreateTemplateModal({ onClose, onCreate }) {
  const [form, setForm] = useState({ icon: "📝", title: "", description: "", category: "Writing", template: "" });
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!form.title.trim() || !form.template.trim()) return;
    setBusy(true);
    try {
      const tpl = await createTemplate(form);
      onCreate(tpl);
      onClose();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="pp-modal-backdrop" role="dialog" aria-modal="true" aria-label="Create template">
      <div className="pp-modal">
        <div className="pp-modal-header">
          <span>Create Template</span>
          <button className="pp-icon-btn" onClick={onClose} aria-label="Close">×</button>
        </div>
        <form className="pp-modal-body" onSubmit={handleSubmit}>
          <div className="pp-field-row">
            <input className="pp-input pp-input--sm" value={form.icon} onChange={e => setForm(f => ({ ...f, icon: e.target.value }))} maxLength={2} style={{ width: 40 }} aria-label="Icon" />
            <input className="pp-input pp-input--sm" placeholder="Title*" value={form.title} onChange={e => setForm(f => ({ ...f, title: e.target.value }))} required aria-label="Title" style={{ flex: 1 }} />
          </div>
          <input className="pp-input" placeholder="Short description" value={form.description} onChange={e => setForm(f => ({ ...f, description: e.target.value }))} aria-label="Description" />
          <select className="pp-input" value={form.category} onChange={e => setForm(f => ({ ...f, category: e.target.value }))} aria-label="Category">
            {CATEGORIES.filter(c => c.id !== "all").map(c => (
              <option key={c.id} value={c.id}>{c.icon} {c.label}</option>
            ))}
          </select>
          <textarea className="pp-input pp-textarea" placeholder="Template content (use [PLACEHOLDERS] for variables)*" value={form.template} onChange={e => setForm(f => ({ ...f, template: e.target.value }))} rows={6} required aria-label="Template content" />
          <div className="pp-modal-actions">
            <button type="button" className="pp-tpl-btn" onClick={onClose}>Cancel</button>
            <button type="submit" className="pp-tpl-btn pp-tpl-btn--primary" disabled={busy}>
              {busy ? "Creating…" : "Create Template"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export default function TemplatesPanel() {
  const [activeCategory, setActiveCategory] = useState("all");
  const [templates, setTemplates] = useState([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [showCreate, setShowCreate] = useState(false);

  const load = useCallback(async (cat = activeCategory) => {
    setLoading(true);
    try {
      const all = await getTemplates(cat);
      setTemplates(all);
    } finally {
      setLoading(false);
    }
  }, [activeCategory]);

  useEffect(() => { load(); }, []);

  const onCategoryChange = (cat) => {
    setActiveCategory(cat);
    setQuery("");
    load(cat);
  };

  const filtered = query.trim()
    ? templates.filter(t => t.title.toLowerCase().includes(query.toLowerCase()) || t.description.toLowerCase().includes(query.toLowerCase()))
    : templates;

  const onDuplicate = async (id) => {
    await duplicateTemplate(id);
    load();
  };

  const onDelete = async (id) => {
    if (!window.confirm("Delete this custom template?")) return;
    await deleteTemplate(id);
    load();
  };

  return (
    <div className="pp-panel" role="tabpanel" aria-label="Prompt templates">
      {/* Toolbar */}
      <div className="pp-panel-toolbar">
        <div className="pp-search-wrap" style={{ flex: 1 }}>
          <span className="pp-search-icon" aria-hidden="true">🔍</span>
          <input
            type="search"
            className="pp-search"
            placeholder="Search templates…"
            value={query}
            onChange={e => setQuery(e.target.value)}
            aria-label="Search templates"
            id="pp-templates-search"
          />
        </div>
        <button className="pp-tpl-btn pp-tpl-btn--primary" onClick={() => setShowCreate(true)} aria-label="Create new template">
          + New
        </button>
      </div>

      {/* Category pills */}
      <div className="pp-cat-scroll" role="tablist" aria-label="Template categories">
        {CATEGORIES.map(cat => (
          <button
            key={cat.id}
            role="tab"
            aria-selected={activeCategory === cat.id}
            className={`pp-cat-pill ${activeCategory === cat.id ? "pp-cat-pill--active" : ""}`}
            onClick={() => onCategoryChange(cat.id)}
          >
            {cat.icon} {cat.label}
          </button>
        ))}
      </div>

      {/* Grid */}
      {loading ? (
        <div className="pp-empty pp-thinking">Loading</div>
      ) : filtered.length === 0 ? (
        <div className="pp-empty">
          <div className="pp-empty-icon">📝</div>
          <div>{query ? "No templates match" : "No templates in this category"}</div>
          <button className="pp-tpl-btn pp-tpl-btn--primary" onClick={() => setShowCreate(true)} style={{ marginTop: 8 }}>
            Create one
          </button>
        </div>
      ) : (
        <div className="pp-tpl-grid">
          {filtered.map(tpl => (
            <TemplateCard
              key={tpl.id}
              tpl={tpl}
              onDuplicate={onDuplicate}
              onDelete={onDelete}
            />
          ))}
        </div>
      )}

      {/* Create modal */}
      {showCreate && (
        <CreateTemplateModal
          onClose={() => setShowCreate(false)}
          onCreate={() => load()}
        />
      )}
    </div>
  );
}
