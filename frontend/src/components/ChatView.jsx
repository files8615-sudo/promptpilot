import React from 'react';
import { Bot, User, Loader2, Copy } from 'lucide-react';

const ChatView = ({ formData, analysisResult, isLoading, streamedPrompt, streamStatus, darkMode, onSaveToLibrary, onRefineWithFeedback }) => {
  return (
    <div className={`flex flex-col h-full max-w-4xl mx-auto rounded-3xl overflow-hidden shadow-2xl ${darkMode ? 'bg-slate-800 border-slate-700' : 'bg-white border-slate-200'}`}>
      <div className="flex-1 overflow-y-auto p-4 sm:p-6 space-y-6">
        
        {/* User Bubble */}
        {formData && (
          <div className="flex gap-4 justify-end">
            <div className={`max-w-[85%] rounded-2xl px-5 py-4 text-[15px] leading-relaxed shadow-sm ${darkMode ? 'bg-indigo-600 text-white' : 'bg-indigo-50 text-indigo-900 border border-indigo-100'}`}>
              <p>{formData.raw_prompt}</p>
            </div>
            <div className="flex-shrink-0 mt-1 h-8 w-8 rounded-full bg-slate-200 flex items-center justify-center">
              <User className="h-5 w-5 text-slate-500" />
            </div>
          </div>
        )}

        {/* Loading Indicator */}
        {isLoading && (
          <div className="flex gap-4">
            <div className="flex-shrink-0 mt-1 h-8 w-8 rounded-full bg-gradient-to-br from-indigo-500 to-cyan-400 flex items-center justify-center shadow-md">
              <Bot className="h-5 w-5 text-white" />
            </div>
             <div className={`flex flex-col gap-3 max-w-[85%] rounded-2xl px-5 py-4 shadow-sm ${darkMode ? 'bg-slate-700 text-slate-300' : 'bg-white border text-slate-900 border-slate-100'}`}>
                <div className="flex items-center gap-2">
                  <Loader2 className="h-5 w-5 animate-spin text-indigo-500" />
                  <span className="text-sm font-medium">
                    Agent is analyzing and refining your prompt...
                    {streamStatus ? ` (${String(streamStatus).toUpperCase()})` : ''}
                  </span>
                </div>
                {streamedPrompt ? (
                  <div className={`relative rounded-xl font-mono text-sm leading-relaxed p-4 border ${darkMode ? 'bg-slate-900 border-slate-600 text-slate-200' : 'bg-slate-50 border-slate-200 text-slate-800'}`}>
                    {streamedPrompt}
                  </div>
                ) : null}
            </div>
          </div>
        )}

        {/* System / AI Bubble */}
        {!isLoading && analysisResult && (
          <div className="flex gap-4">
             <div className="flex-shrink-0 mt-1 h-8 w-8 rounded-full bg-gradient-to-br from-indigo-500 to-cyan-400 flex items-center justify-center shadow-md">
              <Bot className="h-5 w-5 text-white" />
            </div>
            <div className={`flex flex-col gap-4 max-w-[85%] min-w-[60%] rounded-2xl p-5 shadow-sm ${darkMode ? 'bg-slate-700 text-white' : 'bg-white border border-slate-100'}`}>
               <p className={`text-[15px] ${darkMode ? 'text-slate-300' : 'text-slate-600'}`}>
                  I've analyzed your prompt. Here is the optimized version ready for deployment:
               </p>

               <div className={`relative rounded-xl font-mono text-sm leading-relaxed p-5 border ${darkMode ? 'bg-slate-900 border-slate-600 text-slate-200' : 'bg-slate-50 border-slate-200 text-slate-800'}`}>
                  {analysisResult.best_prompt}
                  <button 
                     onClick={() => navigator.clipboard.writeText(analysisResult.best_prompt)}
                     className="absolute top-2 right-2 p-1.5 rounded-md hover:bg-slate-200 dark:hover:bg-slate-800 transition"
                     title="Copy Prompt"
                  >
                     <Copy className="h-4 w-4 text-slate-500" />
                  </button>
               </div>

               {analysisResult.scorecards && analysisResult.scorecards.length > 0 && (
                 <div className="mt-2 grid grid-cols-2 gap-3 sm:grid-cols-4">
                   <div className={`rounded-lg p-3 text-center border ${darkMode ? 'border-slate-600 bg-slate-800/50' : 'bg-slate-50 border-slate-100'}`}>
                      <div className="text-xs uppercase tracking-wider text-slate-500 font-bold mb-1">Score</div>
                      <div className="text-xl font-black text-indigo-500">
                         {Math.round(analysisResult.scorecards.reduce((sum, s) => sum + (s.total_score || 0), 0) / analysisResult.scorecards.length)}/10
                      </div>
                   </div>
                 </div>
               )}

               <div className="mt-4 flex flex-wrap gap-2">
                 <button onClick={onSaveToLibrary} className={`flex items-center gap-2 px-3 py-1.5 text-xs font-semibold rounded-lg border transition-colors ${darkMode ? 'border-slate-600 bg-slate-700 hover:bg-slate-600 text-white' : 'border-slate-200 bg-white hover:bg-slate-50 text-slate-700'}`}>
                   Save chat
                 </button>
                 <button onClick={onRefineWithFeedback} className={`flex items-center gap-2 px-3 py-1.5 text-xs font-semibold rounded-lg border transition-colors ${darkMode ? 'border-indigo-500/30 bg-indigo-500/10 hover:bg-indigo-500/20 text-indigo-300' : 'border-indigo-200 bg-indigo-50 hover:bg-indigo-100 text-indigo-700'}`}>
                   Premium: Refine with AI
                 </button>
               </div>

            </div>
          </div>
        )}
      </div>
      
      {/* Footer / Input area lock */}
      {(!isLoading && analysisResult) && (
        <div className={`p-4 border-t ${darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-100 bg-slate-50'}`}>
           <p className="text-xs text-center text-slate-500 font-medium tracking-wide uppercase">Scroll up to view conversation timeline</p>
        </div>
      )}
    </div>
  );
};

export default ChatView;
