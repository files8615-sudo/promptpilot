import { Outlet, useLocation } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import Sidebar from './Sidebar';
import Header from './Header';
import AuthForm from './AuthForm';
import MetricsDashboard from './MetricsDashboard';
import { useAuth } from '../contexts/AuthContext';
import { useAppStore } from '../store/appStore';
import { ROUTE_MAP, PAGE_TITLES } from '../lib/constants';
import CommandPalette from './ui/CommandPalette';

const MainLayout = () => {
  const { pathname } = useLocation();
  const { user, logout, isAuthenticated } = useAuth();

  const darkMode          = useAppStore(s => s.darkMode);
  const toggleDarkMode    = useAppStore(s => s.toggleDarkMode);
  const notification      = useAppStore(s => s.notification);
  const isLoading         = useAppStore(s => s.isLoading);
  const showAuthScreen    = useAppStore(s => s.showAuthScreen);
  const authMode          = useAppStore(s => s.authMode);
  const setAuthMode       = useAppStore(s => s.setAuthMode);
  const closeAuth         = useAppStore(s => s.closeAuth);
  const openAuth          = useAppStore(s => s.openAuth);
  const clearHistory      = useAppStore(s => s.clearHistory);
  const setAnalysisResult = useAppStore(s => s.setAnalysisResult);

  const currentView = ROUTE_MAP[pathname] || 'home';
  const pageTitle   = PAGE_TITLES[currentView] || 'Prompt Intelligence';
  const isHome      = pathname === '/';

  const statusLabel = isLoading ? 'Analyzing' : 'Ready';

  const handleLogout = () => {
    logout();
    setAnalysisResult(null);
    clearHistory();
  };

  return (
    <div
      className={darkMode ? 'dark' : ''}
      style={{ minHeight: '100vh', background: darkMode ? '#060912' : '#f8fafc' }}
      data-testid="app-shell"
    >
      {/* Layer 0 — grid */}
      <div
        className={`pointer-events-none fixed inset-0 grid-pattern`}
        aria-hidden
        style={{ zIndex: 0, opacity: darkMode ? 1 : 0.6 }}
      />

      {/* Layer 1 — spotlight glow */}
      <div
        className="pointer-events-none fixed inset-0"
        aria-hidden
        style={{
          zIndex: 0,
          background: darkMode
            ? 'radial-gradient(ellipse 80% 50% at 50% -10%, rgba(99,102,241,0.07) 0%, transparent 70%)'
            : 'radial-gradient(ellipse 80% 50% at 50% -10%, rgba(99,102,241,0.05) 0%, transparent 70%)'
        }}
      />

      {/* Layer 2 — content */}
      <div className="relative flex min-h-screen" style={{ zIndex: 1 }}>
        <AnimatePresence>
          {!isHome && (
            <Sidebar
              currentView={currentView}
              statusLabel={statusLabel}
              darkMode={darkMode}
            />
          )}
        </AnimatePresence>

        <div className="flex flex-1 flex-col min-w-0">
          <Header
            currentView={currentView}
            darkMode={darkMode}
            setDarkMode={toggleDarkMode}
            user={user}
            handleLogout={handleLogout}
            pageTitle={pageTitle}
            isAuthenticated={isAuthenticated}
            onRequireLogin={() => openAuth('login')}
          />

          {!isHome && <MetricsDashboard darkMode={darkMode} />}

          <main
            data-testid="app-main"
            className={`flex-1 transition-colors duration-200 ${isHome ? 'overflow-hidden' : 'p-5 md:p-6'}`}
          >
            {/* Notification */}
            <AnimatePresence>
              {notification && (
                <motion.div
                  initial={{ opacity: 0, y: -8, height: 0 }}
                  animate={{ opacity: 1, y: 0, height: 'auto' }}
                  exit={{ opacity: 0, y: -8, height: 0 }}
                  transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
                  className="mb-4 overflow-hidden"
                >
                  <div
                    className="flex items-center gap-3 rounded-[12px] border px-4 py-3 text-[13px] font-medium"
                    style={{
                      background: darkMode ? 'rgba(16,185,129,0.07)' : 'rgba(16,185,129,0.06)',
                      border: '1px solid rgba(16,185,129,0.2)',
                      color: darkMode ? '#34d399' : '#065f46'
                    }}
                  >
                    <span className="flex h-2 w-2 flex-shrink-0 rounded-full bg-emerald-400" />
                    {notification}
                  </div>
                </motion.div>
              )}
            </AnimatePresence>

            {/* Auth modal */}
            <AnimatePresence>
              {showAuthScreen && (
                <motion.div
                  key="auth-overlay"
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  exit={{ opacity: 0 }}
                  transition={{ duration: 0.2 }}
                  className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto p-4"
                  style={{ background: 'rgba(2,4,12,0.8)', backdropFilter: 'blur(12px)' }}
                  onClick={closeAuth}
                >
                  <motion.div
                    initial={{ scale: 0.94, y: 20 }}
                    animate={{ scale: 1, y: 0 }}
                    exit={{ scale: 0.94, y: 20 }}
                    transition={{ duration: 0.28, ease: [0.16, 1, 0.3, 1] }}
                    className="relative my-auto w-full max-w-5xl"
                    onClick={e => e.stopPropagation()}
                  >
                    <button
                      onClick={closeAuth}
                      className="absolute right-4 top-4 z-[60] flex h-8 w-8 items-center justify-center rounded-full text-sm font-bold transition-all"
                      style={{
                        background: darkMode ? 'rgba(255,255,255,0.08)' : '#fff',
                        border: '1px solid rgba(255,255,255,0.12)',
                        color: darkMode ? '#94a3b8' : '#64748b'
                      }}
                    >
                      ✕
                    </button>
                    <AuthForm
                      mode={authMode}
                      onToggleMode={() => setAuthMode(authMode === 'login' ? 'register' : 'login')}
                      onTryPreview={closeAuth}
                    />
                  </motion.div>
                </motion.div>
              )}
            </AnimatePresence>

            <Outlet />
          </main>
        </div>
      </div>

      <CommandPalette />
    </div>
  );
};

export default MainLayout;
