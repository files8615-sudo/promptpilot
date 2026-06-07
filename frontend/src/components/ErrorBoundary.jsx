import React from 'react';
import { AlertTriangle, RefreshCw } from 'lucide-react';
import { captureComponentError } from '../lib/sentry';

/**
 * Global React Error Boundary with Sentry integration.
 * Captures component stack + error to Sentry on crash.
 */
class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null, errorInfo: null };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }

  componentDidCatch(error, errorInfo) {
    this.setState({ errorInfo });
    // Send to Sentry with full component stack
    captureComponentError(error, errorInfo?.componentStack);
  }

  handleReset = () => {
    this.setState({ hasError: false, error: null, errorInfo: null });
  };

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex min-h-screen items-center justify-center bg-gradient-to-br from-slate-950 via-slate-900 to-slate-950 p-6">
          <div className="w-full max-w-lg rounded-3xl border border-red-500/20 bg-white/5 p-8 text-center shadow-2xl backdrop-blur-sm">
            <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-red-500/15">
              <AlertTriangle className="h-7 w-7 text-red-400" />
            </div>
            <h2 className="text-2xl font-bold text-white">Something went wrong</h2>
            <p className="mt-3 text-sm leading-6 text-slate-400">
              An unexpected error occurred. This has been logged automatically.
              You can try reloading this section or refreshing the page.
            </p>

            {import.meta.env.DEV && this.state.error && (
              <pre className="mt-4 max-h-40 overflow-auto rounded-xl bg-slate-800 p-3 text-left text-xs text-red-300">
                {this.state.error.toString()}
                {this.state.errorInfo?.componentStack}
              </pre>
            )}

            <div className="mt-6 flex items-center justify-center gap-3">
              <button
                onClick={this.handleReset}
                className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-indigo-600 to-blue-600 px-5 py-2.5 text-sm font-semibold text-white shadow-md transition-all hover:from-indigo-500 hover:to-blue-500 active:scale-95"
              >
                <RefreshCw className="h-4 w-4" />
                Try Again
              </button>
              <button
                onClick={() => window.location.reload()}
                className="rounded-xl border border-slate-600 px-5 py-2.5 text-sm font-semibold text-slate-300 transition-all hover:bg-slate-800"
              >
                Reload Page
              </button>
            </div>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}

export default ErrorBoundary;
