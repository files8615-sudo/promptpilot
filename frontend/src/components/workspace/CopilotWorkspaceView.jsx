import React, { useState } from 'react';
import { Bot, Send, User, Sparkles, BrainCircuit, AlertCircle } from 'lucide-react';
import { motion, AnimatePresence } from 'framer-motion';

export default function CopilotWorkspaceView() {
  const [query, setQuery] = useState('');
  const [messages, setMessages] = useState([
    {
      id: 1,
      role: 'assistant',
      content: 'Hello. I am the AI Operations Copilot. I have full access to the Runtime Knowledge Graph, Telemetry, and the Governance Ledger. Ask me anything about system health, incidents, or margins.'
    }
  ]);
  const [isTyping, setIsTyping] = useState(false);

  const handleSend = (e) => {
    if (e) e.preventDefault();
    if (!query.trim()) return;

    const newMsg = { id: Date.now(), role: 'user', content: query };
    setMessages([...messages, newMsg]);
    setQuery('');
    setIsTyping(true);

    setTimeout(() => {
      setIsTyping(false);
      setMessages(prev => [...prev, {
        id: Date.now() + 1,
        role: 'assistant',
        content: `I analyzed the Knowledge Graph for that query. Looking at the telemetry from the last 2 hours, the margin drop was caused by a sudden shift in traffic away from the cache layer. \n\nSpecifically, Tenant 'org-zeta-dev' pushed a workload that aggressively bypassed the semantic cache, falling back to the highly expensive 'gpt-4o' provider. I have isolated them to prevent further budget overrun.`,
        insight: true
      }]);
    }, 1500);
  };

  return (
    <div className="min-h-screen bg-app-dark text-white p-8 relative overflow-hidden flex flex-col">
      <div className="absolute inset-0 noise-overlay pointer-events-none" />
      <div className="absolute inset-0 grid-pattern pointer-events-none opacity-40" />

      <div className="max-w-4xl mx-auto w-full flex-1 flex flex-col relative z-10 h-[calc(100vh-4rem)]">
        
        <motion.header 
          initial={{ opacity: 0, y: -20 }}
          animate={{ opacity: 1, y: 0 }}
          className="mb-6 flex flex-col gap-2 shrink-0"
        >
          <div className="flex items-center gap-2">
            <Sparkles className="w-6 h-6 text-indigo-400" />
            <h1 className="text-heading text-gradient">AI Operations Copilot</h1>
          </div>
          <p className="text-secondary text-sm">Natural language investigations powered by the Runtime Knowledge Graph.</p>
        </motion.header>

        {/* Chat Window */}
        <motion.div 
          initial={{ opacity: 0, scale: 0.98 }}
          animate={{ opacity: 1, scale: 1 }}
          className="flex-1 card-glass flex flex-col overflow-hidden mb-6 relative border-indigo-500/20"
        >
          <div className="absolute top-0 inset-x-0 h-1 bg-gradient-to-r from-indigo-500 via-purple-500 to-emerald-500" />
          
          {/* Messages Area */}
          <div className="flex-1 overflow-y-auto p-6 flex flex-col gap-6">
            <AnimatePresence initial={false}>
              {messages.map((msg) => (
                <motion.div 
                  key={msg.id}
                  initial={{ opacity: 0, y: 10, scale: 0.95 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  transition={{ type: "spring", stiffness: 400, damping: 24 }}
                  className={`flex gap-4 ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}
                >
                  {msg.role === 'assistant' && (
                    <div className="w-8 h-8 rounded-full bg-indigo-500/20 border border-indigo-500/30 flex items-center justify-center shrink-0">
                      <Bot className="w-4 h-4 text-indigo-400" />
                    </div>
                  )}
                  
                  <div className={`max-w-[80%] rounded-2xl p-4 ${msg.role === 'user' ? 'bg-indigo-600 text-white' : 'bg-bg-subtle border border-border-faint text-slate-200'}`}>
                    <p className="text-sm leading-relaxed whitespace-pre-wrap">{msg.content}</p>
                    
                    {msg.insight && (
                      <motion.div 
                        initial={{ opacity: 0, height: 0 }}
                        animate={{ opacity: 1, height: 'auto' }}
                        transition={{ delay: 0.3 }}
                        className="mt-4 p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/30 flex gap-3 relative overflow-hidden group"
                      >
                        <div className="absolute inset-0 bg-emerald-500/5 group-hover:bg-emerald-500/10 transition-colors" />
                        <div className="relative">
                          <AlertCircle className="w-5 h-5 text-emerald-400 shrink-0 relative z-10" />
                          <div className="absolute inset-0 bg-emerald-500 blur-sm opacity-40 animate-pulse" />
                        </div>
                        <div className="relative z-10">
                          <div className="text-xs font-bold text-emerald-400 mb-1 flex items-center gap-1">
                            <Sparkles className="w-3 h-3" /> Autonomous Action Executed
                          </div>
                          <div className="text-xs text-emerald-200/80 mb-2">Adjusted routing weights to force semantic caching for org-zeta-dev (Confidence: 99.2%).</div>
                          <div className="flex gap-2">
                            <button className="btn-secondary btn-secondary-dark border-emerald-500/30 hover:border-emerald-500/50 hover:bg-emerald-500/10 text-emerald-400 text-[10px] py-1 px-3 flex items-center gap-1">
                              View Audit Trace
                            </button>
                            <button className="text-[10px] text-red-400 hover:text-red-300 py-1 px-2 transition-colors">
                              Rollback
                            </button>
                          </div>
                        </div>
                      </motion.div>
                    )}
                  </div>

                  {msg.role === 'user' && (
                    <div className="w-8 h-8 rounded-full bg-slate-700 border border-slate-600 flex items-center justify-center shrink-0">
                      <User className="w-4 h-4 text-slate-300" />
                    </div>
                  )}
                </motion.div>
              ))}
            </AnimatePresence>
            
            {isTyping && (
              <div className="flex gap-4 justify-start">
                <div className="w-8 h-8 rounded-full bg-indigo-500/20 border border-indigo-500/30 flex items-center justify-center shrink-0">
                  <Bot className="w-4 h-4 text-indigo-400" />
                </div>
                <div className="bg-bg-subtle border border-border-faint rounded-2xl p-4 flex gap-1 items-center">
                  <div className="w-1.5 h-1.5 rounded-full bg-indigo-400 animate-bounce" style={{ animationDelay: '0ms' }} />
                  <div className="w-1.5 h-1.5 rounded-full bg-indigo-400 animate-bounce" style={{ animationDelay: '150ms' }} />
                  <div className="w-1.5 h-1.5 rounded-full bg-indigo-400 animate-bounce" style={{ animationDelay: '300ms' }} />
                </div>
              </div>
            )}
          </div>

          {/* Input Area */}
          <div className="p-4 bg-bg-raised border-t border-border-faint">
            <form onSubmit={handleSend} className="relative">
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Ask about margin drops, drift anomalies, or tenant activity..."
                className="input-base input-dark w-full pl-4 pr-12 py-3 rounded-xl border-indigo-500/30 focus:border-indigo-500/50 bg-bg-base/50 focus:bg-bg-subtle transition-all shadow-glow"
              />
              <button 
                type="submit" 
                disabled={!query.trim() || isTyping}
                className="absolute right-2 top-1/2 -translate-y-1/2 p-2 rounded-lg bg-indigo-600 text-white hover:bg-indigo-500 disabled:opacity-50 transition-colors"
              >
                <Send className="w-4 h-4" />
              </button>
            </form>
            <div className="flex gap-2 mt-3 overflow-x-auto pb-1 hide-scrollbar">
              <button onClick={() => setQuery('Why did margin drop 8% yesterday?')} className="shrink-0 badge badge-slate hover:bg-indigo-500/20 hover:text-indigo-300 hover:border-indigo-500/30 cursor-pointer transition-colors text-[10px]">"Why did margin drop 8% yesterday?"</button>
              <button onClick={() => setQuery('Show configs correlated with escalation spikes.')} className="shrink-0 badge badge-slate hover:bg-indigo-500/20 hover:text-indigo-300 hover:border-indigo-500/30 cursor-pointer transition-colors text-[10px]">"Show configs correlated with escalation spikes"</button>
            </div>
            <div className="flex gap-2 mt-3 justify-center">
              <span className="text-[10px] text-emerald-400/80 font-mono tracking-wider flex items-center gap-1">
                <BrainCircuit className="w-3 h-3 text-emerald-400 animate-pulse" /> V3 AUTONOMOUS CORE ACTIVE
              </span>
            </div>
          </div>

        </motion.div>
      </div>
    </div>
  );
}
