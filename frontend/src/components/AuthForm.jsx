import React, { useState } from 'react';
import { useAuth } from '../contexts/AuthContext';
import { LogIn, UserPlus, Eye, EyeOff, Sparkles, ShieldCheck, Gauge, BrainCircuit, Boxes } from 'lucide-react';

const AuthForm = ({ mode, onToggleMode, onTryPreview }) => {
  const { login, register, loginWithGoogle } = useAuth();
  const [formData, setFormData] = useState({
    email: '',
    password: '',
    website: ''
  });
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const isLogin = mode === 'login';

  const handleSubmit = async (e) => {
    e.preventDefault();
    setLoading(true);
    setError('');

    // IF-17: Honeypot field check to prevent automated signups
    if (!isLogin && formData.website) {
      setTimeout(() => {
        setLoading(false);
        setError('Verification link sent! Please check your email.');
      }, 1000);
      return;
    }

    try {
      const result = isLogin
        ? await login(formData.email, formData.password)
        : await register(formData.email, formData.password);

      if (!result.success) {
        setError(result.error);
      }
    } catch (err) {
      setError('An unexpected error occurred');
    } finally {
      setLoading(false);
    }
  };

  const handleChange = (e) => {
    setFormData({
      ...formData,
      [e.target.name]: e.target.value
    });
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-950 via-indigo-950 to-slate-900 py-10 px-4 sm:px-6 lg:px-8">
      <div className="mx-auto grid max-w-6xl gap-8 lg:grid-cols-[1.1fr_0.9fr]">
        <section className="rounded-3xl border border-indigo-500/20 bg-white/5 p-8 shadow-2xl backdrop-blur-sm">
          <div className="inline-flex items-center gap-2 rounded-full border border-indigo-300/30 bg-indigo-400/10 px-3 py-1 text-xs font-semibold uppercase tracking-wider text-indigo-200">
            <Sparkles className="h-3.5 w-3.5" />
            AI Prompt Copilot
          </div>
          <h1 className="mt-4 text-4xl font-black leading-tight text-white">
            Build better prompts,
            <span className="block bg-gradient-to-r from-indigo-300 to-cyan-300 bg-clip-text text-transparent">
              ship better AI results
            </span>
          </h1>
          <p className="mt-4 max-w-xl text-sm text-slate-300">
            Optimize, debug, estimate cost, compare variants, and run across multiple models - all in one workflow.
          </p>

          <div className="mt-6 grid gap-3 sm:grid-cols-2">
            <div className="rounded-2xl border border-indigo-400/20 bg-white/5 p-4">
              <div className="mb-2 inline-flex rounded-lg bg-indigo-500/20 p-2 text-indigo-200"><ShieldCheck className="h-4 w-4" /></div>
              <p className="text-sm font-semibold text-white">Prompt Optimizer</p>
              <p className="mt-1 text-xs text-slate-300">Improve clarity, structure, and output quality.</p>
            </div>
            <div className="rounded-2xl border border-indigo-400/20 bg-white/5 p-4">
              <div className="mb-2 inline-flex rounded-lg bg-indigo-500/20 p-2 text-indigo-200"><Gauge className="h-4 w-4" /></div>
              <p className="text-sm font-semibold text-white">Cost Analyzer</p>
              <p className="mt-1 text-xs text-slate-300">Estimate token usage and INR cost before execution.</p>
            </div>
            <div className="rounded-2xl border border-indigo-400/20 bg-white/5 p-4">
              <div className="mb-2 inline-flex rounded-lg bg-indigo-500/20 p-2 text-indigo-200"><BrainCircuit className="h-4 w-4" /></div>
              <p className="text-sm font-semibold text-white">Prompt Debugger</p>
              <p className="mt-1 text-xs text-slate-300">Detect ambiguity, missing context, and risk signals.</p>
            </div>
            <div className="rounded-2xl border border-indigo-400/20 bg-white/5 p-4">
              <div className="mb-2 inline-flex rounded-lg bg-indigo-500/20 p-2 text-indigo-200"><Boxes className="h-4 w-4" /></div>
              <p className="text-sm font-semibold text-white">A/B + Multi-Model</p>
              <p className="mt-1 text-xs text-slate-300">Compare prompt versions across GPT, Claude, Gemini, Ollama, Groq.</p>
            </div>
          </div>
        </section>

        <section className="rounded-3xl border border-white/20 bg-white/95 p-7 shadow-2xl flex flex-col justify-center">
          <div>
            <h2 className="text-center text-3xl font-extrabold text-slate-900">
              {isLogin ? 'Sign in to your account' : 'Create your account'}
            </h2>
            <p className="mt-2 text-center text-sm text-slate-600">
              {isLogin ? "Don't have an account?" : 'Already have an account?'}
              <button
                onClick={onToggleMode}
                className="ml-1 font-medium text-indigo-600 hover:text-indigo-500"
              >
                {isLogin ? 'Sign up' : 'Sign in'}
              </button>
            </p>
          </div>

          <form className="mt-8 space-y-6" onSubmit={handleSubmit}>
            <div className="rounded-md shadow-sm -space-y-px">
              <div>
                <label htmlFor="email" className="sr-only">
                  Email or Username
                </label>
                <input
                  id="email"
                  name="email"
                  type="text"
                  required
                  className="appearance-none rounded-none relative block w-full px-3 py-3 border border-gray-300 placeholder-gray-500 text-gray-900 rounded-t-md focus:outline-none focus:ring-indigo-500 focus:border-indigo-500 focus:z-10 sm:text-sm"
                  placeholder="Email address or username"
                  value={formData.email}
                  onChange={handleChange}
                />
              </div>

              <div>
                <label htmlFor="password" className="sr-only">
                  Password
                </label>
                <div className="relative">
                  <input
                    id="password"
                    name="password"
                    type={showPassword ? 'text' : 'password'}
                    required
                    className="appearance-none rounded-none relative block w-full px-3 py-3 pr-10 border border-gray-300 placeholder-gray-500 text-gray-900 rounded-b-md focus:outline-none focus:ring-indigo-500 focus:border-indigo-500 focus:z-10 sm:text-sm"
                    placeholder="Password"
                    value={formData.password}
                    onChange={handleChange}
                  />
                  <button
                    type="button"
                    className="absolute inset-y-0 right-0 pr-3 flex items-center"
                    onClick={() => setShowPassword(!showPassword)}
                  >
                    {showPassword ? (
                      <EyeOff className="h-4 w-4 text-gray-400" />
                    ) : (
                      <Eye className="h-4 w-4 text-gray-400" />
                    )}
                  </button>
                </div>
              </div>
              {/* Invisible honeypot field to prevent bot spam */}
              <div style={{ display: 'none', position: 'absolute', left: '-9999px' }} aria-hidden="true">
                <label htmlFor="website">Website</label>
                <input
                  id="website"
                  name="website"
                  type="text"
                  tabIndex="-1"
                  autoComplete="off"
                  value={formData.website}
                  onChange={handleChange}
                />
              </div>
            </div>

            {error && (
              <div className="rounded-md bg-red-50 p-4">
                <div className="text-sm text-red-700">{error}</div>
              </div>
            )}

            <div>
              <button
                type="submit"
                disabled={loading}
                className="group relative w-full flex justify-center py-3 px-4 border border-transparent text-sm font-medium rounded-xl text-white bg-gradient-to-r from-indigo-600 to-blue-600 hover:from-indigo-700 hover:to-blue-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-indigo-500 disabled:opacity-50 disabled:cursor-not-allowed mb-3"
              >
                {loading ? (
                  <div className="animate-spin rounded-full h-5 w-5 border-b-2 border-white"></div>
                ) : (
                  <>
                    {isLogin ? (
                      <LogIn className="h-5 w-5 mr-2" />
                    ) : (
                      <UserPlus className="h-5 w-5 mr-2" />
                    )}
                    {isLogin ? 'Sign in' : 'Sign up'}
                  </>
                )}
              </button>
              
              <div className="relative my-4">
                <div className="absolute inset-0 flex items-center">
                  <div className="w-full border-t border-gray-300"></div>
                </div>
                <div className="relative flex justify-center text-sm">
                  <span className="px-2 bg-white text-gray-500">Or continue with</span>
                </div>
              </div>

              <button
                type="button"
                onClick={loginWithGoogle}
                disabled={loading}
                className="group relative w-full flex justify-center py-3 px-4 border border-gray-300 text-sm font-medium rounded-xl text-gray-700 bg-white hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-indigo-500 disabled:opacity-50 disabled:cursor-not-allowed"
              >
                <svg className="w-5 h-5 mr-2" viewBox="0 0 24 24">
                  <path
                    fill="currentColor"
                    d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z"
                  />
                  <path
                    fill="#34A853"
                    d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"
                  />
                  <path
                    fill="#FBBC05"
                    d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z"
                  />
                  <path
                    fill="#EA4335"
                    d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z"
                  />
                  <path fill="none" d="M1 1h22v22H1z" />
                </svg>
                Google
              </button>
            </div>
            
            <button
              type="button"
              onClick={onTryPreview}
              className="mt-3 w-full rounded-xl bg-transparent px-4 py-2 text-sm font-semibold text-slate-500 transition hover:text-slate-800"
            >
              Try Preview First
            </button>
          </form>
        </section>
      </div>
    </div>
  );
};

export default AuthForm;