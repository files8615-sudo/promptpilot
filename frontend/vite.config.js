import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import { sentryVitePlugin } from '@sentry/vite-plugin'

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  if (env.SENTRY_AUTH_TOKEN) {
    process.env.SENTRY_AUTH_TOKEN = env.SENTRY_AUTH_TOKEN;
    process.env.SENTRY_ORG = env.SENTRY_ORG || 'promptpilot';
    process.env.SENTRY_PROJECT = env.SENTRY_PROJECT || 'promptpilot-frontend';
    console.log("VITE CONFIG SENTRY_PROJECT IS:", process.env.SENTRY_PROJECT);
    console.log("VITE CONFIG SENTRY_AUTH_TOKEN IS:", process.env.SENTRY_AUTH_TOKEN.substring(0, 15) + "...");
  }

  return {
    plugins: [
      react(),
      // Only configure Sentry plugin if token is present to avoid failing builds in local dev without Sentry
      env.SENTRY_AUTH_TOKEN && sentryVitePlugin({
        org: env.SENTRY_ORG || 'promptpilot',
        project: env.SENTRY_PROJECT || 'promptpilot-frontend',
        authToken: env.SENTRY_AUTH_TOKEN,
        // Prevent upload failures (due to incorrect keys, network issues, or offline mode) from crashing the build
        errorHandler(err) {
          console.warn("[Sentry Plugin] Warning: Sourcemap upload failed:", err.message);
        }
      }),

    ].filter(Boolean),

  build: {
    sourcemap: true, // Required for Sentry source map uploads
    rollupOptions: {
      output: {

        manualChunks: {
          // Split heavy vendor deps into separate cacheable chunks
          'vendor-react': ['react', 'react-dom', 'react-router-dom'],
          'vendor-query': ['@tanstack/react-query'],
          'vendor-charts': ['recharts'],
          'vendor-supabase': ['@supabase/supabase-js'],
          'vendor-zustand': ['zustand'],
        },
      },
    },
  },
  server: {
    host: '0.0.0.0',

    // 🔥 THIS IS THE REAL FIX
    allowedHosts: [
      '.trycloudflare.com'   // allow ALL Cloudflare tunnel domains
    ],
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
        // Keep /api prefix intact — backend routes are mounted at /api/*
      },
      // v2.6 Governance Dashboard API
      '/governance': {
        target: 'http://localhost:8000',
        changeOrigin: true,
        // Backend mounts at /api/governance — rewrite to match
        rewrite: (path) => path.replace(/^\/governance/, '/api/governance')
      }
    }
  }
}
})
