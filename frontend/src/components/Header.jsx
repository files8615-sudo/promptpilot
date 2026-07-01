import { motion } from 'framer-motion';
import { Sun, Moon, LogOut, Command, Sparkles } from 'lucide-react';

const Header = ({
  currentView, darkMode, setDarkMode, user, handleLogout,
  pageTitle, isAuthenticated, onRequireLogin
}) => {
  const displayName = user?.username || user?.email?.split('@')[0] || '';
  const initial = displayName.charAt(0).toUpperCase();

  return (
    <motion.header
      initial={{ y: -4, opacity: 0 }}
      animate={{ y: 0, opacity: 1 }}
      transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}
      className={`sticky top-0 z-30 flex-shrink-0 ${darkMode ? 'header-dark' : 'header-light'}`}
    >
      <div className="flex items-center justify-between gap-4 px-5 h-[56px]">

        {/* Left â€” breadcrumb */}
        <div className="flex items-center gap-3 min-w-0">
          {/* Breadcrumb */}
          <div className="flex items-center gap-2">
            <span className={`text-[11px] font-semibold uppercase tracking-[0.1em] ${darkMode ? 'text-slate-700' : 'text-slate-400'}`}>
              Prompt Intelligence
            </span>
            <span className={`text-[11px] ${darkMode ? 'text-slate-700' : 'text-slate-300'}`}>/</span>
            <span className={`text-[13px] font-semibold truncate ${darkMode ? 'text-white' : 'text-slate-900'}`}>
              {currentView === 'home' && user ? (
                <>Welcome, <span className="text-gradient">{displayName}</span></>
              ) : pageTitle}
            </span>
          </div>
        </div>

        {/* Right â€” actions */}
        <div className="flex items-center gap-2 flex-shrink-0">

          {/* âŒ˜K hint */}
          <div className={`hidden sm:flex items-center gap-1.5 rounded-[8px] px-2.5 py-1.5 text-[11px] font-medium cursor-pointer transition-colors ${
            darkMode
              ? 'bg-white/[0.04] border border-white/[0.07] text-slate-500 hover:bg-white/[0.07]'
              : 'bg-slate-100 border border-slate-200 text-slate-400 hover:bg-slate-200'
          }`}>
            <Command className="h-3 w-3" />
            <span>K</span>
          </div>

          {/* Dark mode toggle */}
          <button
            onClick={setDarkMode}
            aria-label="Toggle theme"
            className={`relative flex h-8 w-8 items-center justify-center rounded-[9px] transition-all duration-200 ${
              darkMode
                ? 'bg-white/[0.05] border border-white/[0.08] text-amber-300 hover:bg-white/[0.09]'
                : 'bg-white border border-slate-200 text-slate-500 hover:border-slate-300 shadow-sm'
            }`}
          >
            <motion.div
              key={darkMode ? 'sun' : 'moon'}
              initial={{ scale: 0.5, rotate: -90, opacity: 0 }}
              animate={{ scale: 1, rotate: 0, opacity: 1 }}
              transition={{ duration: 0.2 }}
            >
              {darkMode ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            </motion.div>
          </button>

          {/* User chip */}
          <div className={`hidden sm:flex items-center gap-2 rounded-[9px] px-2.5 py-1.5 ${
            darkMode
              ? 'bg-white/[0.04] border border-white/[0.07]'
              : 'bg-white border border-slate-200 shadow-sm'
          }`}>
            {/* Avatar */}
            <div
              className="h-5 w-5 rounded-full flex items-center justify-center text-[9px] font-bold text-white flex-shrink-0"
              style={{ background: 'linear-gradient(135deg, #6366f1, #7c3aed)' }}
            >
              {initial}
            </div>
            <span className={`text-[12.5px] font-medium max-w-[90px] truncate ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>
              {displayName}
            </span>
          </div>

          {/* Auth action */}
          {isAuthenticated ? (
            <button
              onClick={handleLogout}
              aria-label="Sign out"
              className={`flex h-8 w-8 items-center justify-center rounded-[9px] transition-all duration-200 ${
                darkMode
                  ? 'bg-white/[0.04] border border-white/[0.07] text-slate-500 hover:bg-red-500/[0.12] hover:text-red-400 hover:border-red-500/20'
                  : 'bg-white border border-slate-200 text-slate-400 hover:bg-red-50 hover:text-red-600 hover:border-red-200 shadow-sm'
              }`}
            >
              <LogOut className="h-3.5 w-3.5" />
            </button>
          ) : (
            <motion.button
              onClick={onRequireLogin}
              whileHover={{ y: -1 }}
              whileTap={{ scale: 0.97 }}
              className="btn-primary text-[12.5px] px-4 py-1.5 rounded-[9px]"
            >
              <Sparkles className="h-3 w-3" />
              Sign in
            </motion.button>
          )}
        </div>
      </div>
    </motion.header>
  );
};

export default Header;
