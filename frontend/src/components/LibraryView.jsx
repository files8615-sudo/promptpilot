import { useMemo, useState } from 'react';

const getCategory = (profession = '') => {
  const p = profession.toLowerCase();
  if (p.includes('marketing') || p.includes('brand') || p.includes('seo') || p.includes('social') || p.includes('pr')) return 'Marketing';
  if (p.includes('sales') || p.includes('agency')) return 'Sales';
  if (p.includes('product')) return 'Product';
  if (p.includes('support') || p.includes('success')) return 'Customer';
  if (p.includes('hr') || p.includes('hiring')) return 'HR';
  if (p.includes('qa') || p.includes('technical writer') || p.includes('engineer')) return 'Technical';
  if (p.includes('project') || p.includes('operations') || p.includes('business')) return 'Operations';
  return 'General';
};

const LibraryView = ({ expertPrompts, savedPrompts, onSelectExpertPrompt, darkMode }) => {
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedCategory, setSelectedCategory] = useState('All');

  const categories = useMemo(() => {
    const unique = Array.from(new Set(expertPrompts.map((item) => getCategory(item.profession))));
    return ['All', ...unique];
  }, [expertPrompts]);

  const filteredPrompts = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return expertPrompts.filter((item) => {
      const matchesCategory = selectedCategory === 'All' || getCategory(item.profession) === selectedCategory;
      const matchesQuery =
        !q ||
        item.title.toLowerCase().includes(q) ||
        item.profession.toLowerCase().includes(q) ||
        item.prompt.toLowerCase().includes(q);
      return matchesCategory && matchesQuery;
    });
  }, [expertPrompts, searchQuery, selectedCategory]);

  return (
    <div className="space-y-6">
      <div className="grid gap-6 lg:grid-cols-1">
        <div className={`rounded-2xl border ${darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'} p-6 shadow-sm`}>
          <div className="mb-4">
            <p className={`text-sm font-semibold ${darkMode ? 'text-white' : 'text-slate-900'}`}>Expert Prompts Library</p>
            <p className={`text-sm ${darkMode ? 'text-slate-400' : 'text-slate-500'}`}>Select an expert prompt and load it into the Analyze view.</p>
          </div>
          <div className="mb-4 grid gap-3 md:grid-cols-[1fr_220px]">
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search by title, profession, or prompt text..."
              className={`rounded-xl border px-3 py-2 text-sm outline-none ${darkMode ? 'border-slate-600 bg-slate-700 text-slate-100 placeholder:text-slate-400' : 'border-slate-200 bg-white text-slate-900 placeholder:text-slate-400'}`}
            />
            <select
              value={selectedCategory}
              onChange={(e) => setSelectedCategory(e.target.value)}
              className={`rounded-xl border px-3 py-2 text-sm outline-none ${darkMode ? 'border-slate-600 bg-slate-700 text-slate-100' : 'border-slate-200 bg-white text-slate-900'}`}
            >
              {categories.map((category) => (
                <option key={category} value={category}>
                  {category}
                </option>
              ))}
            </select>
          </div>
          <p className={`mb-3 text-xs ${darkMode ? 'text-slate-400' : 'text-slate-500'}`}>
            Showing {filteredPrompts.length} of {expertPrompts.length} prompts
          </p>
          <div className="grid gap-3">
            {filteredPrompts.map((item) => (
              <div key={item.id} className={`rounded-2xl border ${darkMode ? 'border-slate-600 bg-slate-700' : 'border-slate-200 bg-white'} p-4 shadow-sm`}>
                <div className="flex items-center justify-between gap-3">
                  <div>
                    <p className={`text-sm font-semibold ${darkMode ? 'text-white' : 'text-slate-900'}`}>{item.title}</p>
                    <p className={`text-xs ${darkMode ? 'text-slate-400' : 'text-slate-500'}`}>
                      {item.profession} · {getCategory(item.profession)}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => onSelectExpertPrompt(item.prompt)}
                    className="rounded-full bg-blue-600 px-3 py-2 text-xs font-semibold text-white hover:bg-blue-700"
                  >
                    Load prompt
                  </button>
                </div>
                <pre className={`mt-3 whitespace-pre-wrap rounded-2xl p-3 text-sm ${darkMode ? 'bg-slate-600 text-slate-100' : 'bg-slate-50 text-slate-700'}`}>{item.prompt}</pre>
              </div>
            ))}
            {filteredPrompts.length === 0 && (
              <div className={`rounded-2xl border p-4 text-sm ${darkMode ? 'border-slate-600 bg-slate-700 text-slate-300' : 'border-slate-200 bg-slate-50 text-slate-600'}`}>
                No prompts match your search/filter. Try a different keyword or category.
              </div>
            )}
          </div>
        </div>

        <div className="grid gap-6 lg:grid-cols-2">
          {savedPrompts.length > 0 ? (
            savedPrompts.map((item) => (
              <div key={item.id} className={`rounded-2xl border ${darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'} p-6 shadow-sm`}>
                <div className="flex items-center justify-between gap-3">
                  <div>
                    <p className={`text-sm ${darkMode ? 'text-slate-400' : 'text-slate-500'}`}>Saved Prompt</p>
                    <h3 className={`text-lg font-semibold ${darkMode ? 'text-white' : 'text-slate-900'}`}>{item.title}</h3>
                  </div>
                  <span className={`rounded-full px-3 py-1 text-xs ${darkMode ? 'bg-slate-700 text-slate-300' : 'bg-slate-100 text-slate-600'}`}>{new Date(item.created_at).toLocaleDateString()}</span>
                </div>
                <div className={`mt-4 text-sm ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>
                  <p className="mb-2 font-medium">Raw prompt</p>
                  <pre className={`whitespace-pre-wrap rounded-xl p-3 text-sm ${darkMode ? 'bg-slate-700 text-slate-100' : 'bg-slate-50 text-slate-700'}`}>{item.raw_prompt}</pre>
                </div>
                <div className={`mt-4 text-sm ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>
                  <p className="mb-2 font-medium">Optimized prompt</p>
                  <pre className={`whitespace-pre-wrap rounded-xl p-3 text-sm ${darkMode ? 'bg-slate-700 text-slate-100' : 'bg-slate-50 text-slate-700'}`}>{item.best_prompt}</pre>
                </div>
              </div>
            ))
          ) : (
            <div className={`rounded-2xl border ${darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'} p-6 shadow-sm ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>
              <h3 className="text-lg font-semibold mb-2">Saved Prompt Library is empty</h3>
              <p className="text-sm text-slate-600 dark:text-slate-400">Save your first optimized prompt by analyzing it and clicking "Save to Library".</p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default LibraryView;