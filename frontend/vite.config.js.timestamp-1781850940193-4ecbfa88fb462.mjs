// vite.config.js
import { defineConfig, loadEnv } from "file:///C:/Users/omkar/OneDrive/Desktop/Agent_Promte/frontend/node_modules/vite/dist/node/index.js";
import react from "file:///C:/Users/omkar/OneDrive/Desktop/Agent_Promte/frontend/node_modules/@vitejs/plugin-react/dist/index.js";
import { sentryVitePlugin } from "file:///C:/Users/omkar/OneDrive/Desktop/Agent_Promte/frontend/node_modules/@sentry/vite-plugin/dist/esm/index.mjs";
var vite_config_default = defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  if (env.SENTRY_AUTH_TOKEN) {
    process.env.SENTRY_AUTH_TOKEN = env.SENTRY_AUTH_TOKEN;
    process.env.SENTRY_ORG = env.SENTRY_ORG || "promptpilot";
    process.env.SENTRY_PROJECT = env.SENTRY_PROJECT || "promptpilot-frontend";
    console.log("VITE CONFIG SENTRY_PROJECT IS:", process.env.SENTRY_PROJECT);
    console.log("VITE CONFIG SENTRY_AUTH_TOKEN IS:", process.env.SENTRY_AUTH_TOKEN.substring(0, 15) + "...");
  }
  return {
    plugins: [
      react(),
      // Only configure Sentry plugin if token is present to avoid failing builds in local dev without Sentry
      env.SENTRY_AUTH_TOKEN && sentryVitePlugin({
        org: env.SENTRY_ORG || "promptpilot",
        project: env.SENTRY_PROJECT || "promptpilot-frontend",
        authToken: env.SENTRY_AUTH_TOKEN,
        // Prevent upload failures (due to incorrect keys, network issues, or offline mode) from crashing the build
        errorHandler(err) {
          console.warn("[Sentry Plugin] Warning: Sourcemap upload failed:", err.message);
        }
      })
    ].filter(Boolean),
    build: {
      sourcemap: true,
      // Required for Sentry source map uploads
      rollupOptions: {
        output: {
          manualChunks: {
            // Split heavy vendor deps into separate cacheable chunks
            "vendor-react": ["react", "react-dom", "react-router-dom"],
            "vendor-query": ["@tanstack/react-query"],
            "vendor-charts": ["recharts"],
            "vendor-supabase": ["@supabase/supabase-js"],
            "vendor-zustand": ["zustand"]
          }
        }
      }
    },
    server: {
      host: "0.0.0.0",
      // 🔥 THIS IS THE REAL FIX
      allowedHosts: [
        ".trycloudflare.com"
        // allow ALL Cloudflare tunnel domains
      ],
      proxy: {
        "/api": {
          target: "http://localhost:8000",
          changeOrigin: true
          // Keep /api prefix intact — backend routes are mounted at /api/*
        },
        // v2.6 Governance Dashboard API
        "/governance": {
          target: "http://localhost:8000",
          changeOrigin: true,
          // Backend mounts at /api/governance — rewrite to match
          rewrite: (path) => path.replace(/^\/governance/, "/api/governance")
        }
      }
    }
  };
});
export {
  vite_config_default as default
};
//# sourceMappingURL=data:application/json;base64,ewogICJ2ZXJzaW9uIjogMywKICAic291cmNlcyI6IFsidml0ZS5jb25maWcuanMiXSwKICAic291cmNlc0NvbnRlbnQiOiBbImNvbnN0IF9fdml0ZV9pbmplY3RlZF9vcmlnaW5hbF9kaXJuYW1lID0gXCJDOlxcXFxVc2Vyc1xcXFxvbWthclxcXFxPbmVEcml2ZVxcXFxEZXNrdG9wXFxcXEFnZW50X1Byb210ZVxcXFxmcm9udGVuZFwiO2NvbnN0IF9fdml0ZV9pbmplY3RlZF9vcmlnaW5hbF9maWxlbmFtZSA9IFwiQzpcXFxcVXNlcnNcXFxcb21rYXJcXFxcT25lRHJpdmVcXFxcRGVza3RvcFxcXFxBZ2VudF9Qcm9tdGVcXFxcZnJvbnRlbmRcXFxcdml0ZS5jb25maWcuanNcIjtjb25zdCBfX3ZpdGVfaW5qZWN0ZWRfb3JpZ2luYWxfaW1wb3J0X21ldGFfdXJsID0gXCJmaWxlOi8vL0M6L1VzZXJzL29ta2FyL09uZURyaXZlL0Rlc2t0b3AvQWdlbnRfUHJvbXRlL2Zyb250ZW5kL3ZpdGUuY29uZmlnLmpzXCI7aW1wb3J0IHsgZGVmaW5lQ29uZmlnLCBsb2FkRW52IH0gZnJvbSAndml0ZSdcclxuaW1wb3J0IHJlYWN0IGZyb20gJ0B2aXRlanMvcGx1Z2luLXJlYWN0J1xyXG5pbXBvcnQgeyBzZW50cnlWaXRlUGx1Z2luIH0gZnJvbSAnQHNlbnRyeS92aXRlLXBsdWdpbidcclxuXHJcbi8vIGh0dHBzOi8vdml0ZWpzLmRldi9jb25maWcvXHJcbmV4cG9ydCBkZWZhdWx0IGRlZmluZUNvbmZpZygoeyBtb2RlIH0pID0+IHtcclxuICBjb25zdCBlbnYgPSBsb2FkRW52KG1vZGUsIHByb2Nlc3MuY3dkKCksICcnKTtcclxuICBpZiAoZW52LlNFTlRSWV9BVVRIX1RPS0VOKSB7XHJcbiAgICBwcm9jZXNzLmVudi5TRU5UUllfQVVUSF9UT0tFTiA9IGVudi5TRU5UUllfQVVUSF9UT0tFTjtcclxuICAgIHByb2Nlc3MuZW52LlNFTlRSWV9PUkcgPSBlbnYuU0VOVFJZX09SRyB8fCAncHJvbXB0cGlsb3QnO1xyXG4gICAgcHJvY2Vzcy5lbnYuU0VOVFJZX1BST0pFQ1QgPSBlbnYuU0VOVFJZX1BST0pFQ1QgfHwgJ3Byb21wdHBpbG90LWZyb250ZW5kJztcclxuICAgIGNvbnNvbGUubG9nKFwiVklURSBDT05GSUcgU0VOVFJZX1BST0pFQ1QgSVM6XCIsIHByb2Nlc3MuZW52LlNFTlRSWV9QUk9KRUNUKTtcclxuICAgIGNvbnNvbGUubG9nKFwiVklURSBDT05GSUcgU0VOVFJZX0FVVEhfVE9LRU4gSVM6XCIsIHByb2Nlc3MuZW52LlNFTlRSWV9BVVRIX1RPS0VOLnN1YnN0cmluZygwLCAxNSkgKyBcIi4uLlwiKTtcclxuICB9XHJcblxyXG4gIHJldHVybiB7XHJcbiAgICBwbHVnaW5zOiBbXHJcbiAgICAgIHJlYWN0KCksXHJcbiAgICAgIC8vIE9ubHkgY29uZmlndXJlIFNlbnRyeSBwbHVnaW4gaWYgdG9rZW4gaXMgcHJlc2VudCB0byBhdm9pZCBmYWlsaW5nIGJ1aWxkcyBpbiBsb2NhbCBkZXYgd2l0aG91dCBTZW50cnlcclxuICAgICAgZW52LlNFTlRSWV9BVVRIX1RPS0VOICYmIHNlbnRyeVZpdGVQbHVnaW4oe1xyXG4gICAgICAgIG9yZzogZW52LlNFTlRSWV9PUkcgfHwgJ3Byb21wdHBpbG90JyxcclxuICAgICAgICBwcm9qZWN0OiBlbnYuU0VOVFJZX1BST0pFQ1QgfHwgJ3Byb21wdHBpbG90LWZyb250ZW5kJyxcclxuICAgICAgICBhdXRoVG9rZW46IGVudi5TRU5UUllfQVVUSF9UT0tFTixcclxuICAgICAgICAvLyBQcmV2ZW50IHVwbG9hZCBmYWlsdXJlcyAoZHVlIHRvIGluY29ycmVjdCBrZXlzLCBuZXR3b3JrIGlzc3Vlcywgb3Igb2ZmbGluZSBtb2RlKSBmcm9tIGNyYXNoaW5nIHRoZSBidWlsZFxyXG4gICAgICAgIGVycm9ySGFuZGxlcihlcnIpIHtcclxuICAgICAgICAgIGNvbnNvbGUud2FybihcIltTZW50cnkgUGx1Z2luXSBXYXJuaW5nOiBTb3VyY2VtYXAgdXBsb2FkIGZhaWxlZDpcIiwgZXJyLm1lc3NhZ2UpO1xyXG4gICAgICAgIH1cclxuICAgICAgfSksXHJcblxyXG4gICAgXS5maWx0ZXIoQm9vbGVhbiksXHJcblxyXG4gIGJ1aWxkOiB7XHJcbiAgICBzb3VyY2VtYXA6IHRydWUsIC8vIFJlcXVpcmVkIGZvciBTZW50cnkgc291cmNlIG1hcCB1cGxvYWRzXHJcbiAgICByb2xsdXBPcHRpb25zOiB7XHJcbiAgICAgIG91dHB1dDoge1xyXG5cclxuICAgICAgICBtYW51YWxDaHVua3M6IHtcclxuICAgICAgICAgIC8vIFNwbGl0IGhlYXZ5IHZlbmRvciBkZXBzIGludG8gc2VwYXJhdGUgY2FjaGVhYmxlIGNodW5rc1xyXG4gICAgICAgICAgJ3ZlbmRvci1yZWFjdCc6IFsncmVhY3QnLCAncmVhY3QtZG9tJywgJ3JlYWN0LXJvdXRlci1kb20nXSxcclxuICAgICAgICAgICd2ZW5kb3ItcXVlcnknOiBbJ0B0YW5zdGFjay9yZWFjdC1xdWVyeSddLFxyXG4gICAgICAgICAgJ3ZlbmRvci1jaGFydHMnOiBbJ3JlY2hhcnRzJ10sXHJcbiAgICAgICAgICAndmVuZG9yLXN1cGFiYXNlJzogWydAc3VwYWJhc2Uvc3VwYWJhc2UtanMnXSxcclxuICAgICAgICAgICd2ZW5kb3ItenVzdGFuZCc6IFsnenVzdGFuZCddLFxyXG4gICAgICAgIH0sXHJcbiAgICAgIH0sXHJcbiAgICB9LFxyXG4gIH0sXHJcbiAgc2VydmVyOiB7XHJcbiAgICBob3N0OiAnMC4wLjAuMCcsXHJcblxyXG4gICAgLy8gXHVEODNEXHVERDI1IFRISVMgSVMgVEhFIFJFQUwgRklYXHJcbiAgICBhbGxvd2VkSG9zdHM6IFtcclxuICAgICAgJy50cnljbG91ZGZsYXJlLmNvbScgICAvLyBhbGxvdyBBTEwgQ2xvdWRmbGFyZSB0dW5uZWwgZG9tYWluc1xyXG4gICAgXSxcclxuICAgIHByb3h5OiB7XHJcbiAgICAgICcvYXBpJzoge1xyXG4gICAgICAgIHRhcmdldDogJ2h0dHA6Ly9sb2NhbGhvc3Q6ODAwMCcsXHJcbiAgICAgICAgY2hhbmdlT3JpZ2luOiB0cnVlLFxyXG4gICAgICAgIC8vIEtlZXAgL2FwaSBwcmVmaXggaW50YWN0IFx1MjAxNCBiYWNrZW5kIHJvdXRlcyBhcmUgbW91bnRlZCBhdCAvYXBpLypcclxuICAgICAgfSxcclxuICAgICAgLy8gdjIuNiBHb3Zlcm5hbmNlIERhc2hib2FyZCBBUElcclxuICAgICAgJy9nb3Zlcm5hbmNlJzoge1xyXG4gICAgICAgIHRhcmdldDogJ2h0dHA6Ly9sb2NhbGhvc3Q6ODAwMCcsXHJcbiAgICAgICAgY2hhbmdlT3JpZ2luOiB0cnVlLFxyXG4gICAgICAgIC8vIEJhY2tlbmQgbW91bnRzIGF0IC9hcGkvZ292ZXJuYW5jZSBcdTIwMTQgcmV3cml0ZSB0byBtYXRjaFxyXG4gICAgICAgIHJld3JpdGU6IChwYXRoKSA9PiBwYXRoLnJlcGxhY2UoL15cXC9nb3Zlcm5hbmNlLywgJy9hcGkvZ292ZXJuYW5jZScpXHJcbiAgICAgIH1cclxuICAgIH1cclxuICB9XHJcbn1cclxufSlcclxuXHIiXSwKICAibWFwcGluZ3MiOiAiO0FBQStWLFNBQVMsY0FBYyxlQUFlO0FBQ3JZLE9BQU8sV0FBVztBQUNsQixTQUFTLHdCQUF3QjtBQUdqQyxJQUFPLHNCQUFRLGFBQWEsQ0FBQyxFQUFFLEtBQUssTUFBTTtBQUN4QyxRQUFNLE1BQU0sUUFBUSxNQUFNLFFBQVEsSUFBSSxHQUFHLEVBQUU7QUFDM0MsTUFBSSxJQUFJLG1CQUFtQjtBQUN6QixZQUFRLElBQUksb0JBQW9CLElBQUk7QUFDcEMsWUFBUSxJQUFJLGFBQWEsSUFBSSxjQUFjO0FBQzNDLFlBQVEsSUFBSSxpQkFBaUIsSUFBSSxrQkFBa0I7QUFDbkQsWUFBUSxJQUFJLGtDQUFrQyxRQUFRLElBQUksY0FBYztBQUN4RSxZQUFRLElBQUkscUNBQXFDLFFBQVEsSUFBSSxrQkFBa0IsVUFBVSxHQUFHLEVBQUUsSUFBSSxLQUFLO0FBQUEsRUFDekc7QUFFQSxTQUFPO0FBQUEsSUFDTCxTQUFTO0FBQUEsTUFDUCxNQUFNO0FBQUE7QUFBQSxNQUVOLElBQUkscUJBQXFCLGlCQUFpQjtBQUFBLFFBQ3hDLEtBQUssSUFBSSxjQUFjO0FBQUEsUUFDdkIsU0FBUyxJQUFJLGtCQUFrQjtBQUFBLFFBQy9CLFdBQVcsSUFBSTtBQUFBO0FBQUEsUUFFZixhQUFhLEtBQUs7QUFDaEIsa0JBQVEsS0FBSyxxREFBcUQsSUFBSSxPQUFPO0FBQUEsUUFDL0U7QUFBQSxNQUNGLENBQUM7QUFBQSxJQUVILEVBQUUsT0FBTyxPQUFPO0FBQUEsSUFFbEIsT0FBTztBQUFBLE1BQ0wsV0FBVztBQUFBO0FBQUEsTUFDWCxlQUFlO0FBQUEsUUFDYixRQUFRO0FBQUEsVUFFTixjQUFjO0FBQUE7QUFBQSxZQUVaLGdCQUFnQixDQUFDLFNBQVMsYUFBYSxrQkFBa0I7QUFBQSxZQUN6RCxnQkFBZ0IsQ0FBQyx1QkFBdUI7QUFBQSxZQUN4QyxpQkFBaUIsQ0FBQyxVQUFVO0FBQUEsWUFDNUIsbUJBQW1CLENBQUMsdUJBQXVCO0FBQUEsWUFDM0Msa0JBQWtCLENBQUMsU0FBUztBQUFBLFVBQzlCO0FBQUEsUUFDRjtBQUFBLE1BQ0Y7QUFBQSxJQUNGO0FBQUEsSUFDQSxRQUFRO0FBQUEsTUFDTixNQUFNO0FBQUE7QUFBQSxNQUdOLGNBQWM7QUFBQSxRQUNaO0FBQUE7QUFBQSxNQUNGO0FBQUEsTUFDQSxPQUFPO0FBQUEsUUFDTCxRQUFRO0FBQUEsVUFDTixRQUFRO0FBQUEsVUFDUixjQUFjO0FBQUE7QUFBQSxRQUVoQjtBQUFBO0FBQUEsUUFFQSxlQUFlO0FBQUEsVUFDYixRQUFRO0FBQUEsVUFDUixjQUFjO0FBQUE7QUFBQSxVQUVkLFNBQVMsQ0FBQyxTQUFTLEtBQUssUUFBUSxpQkFBaUIsaUJBQWlCO0FBQUEsUUFDcEU7QUFBQSxNQUNGO0FBQUEsSUFDRjtBQUFBLEVBQ0Y7QUFDQSxDQUFDOyIsCiAgIm5hbWVzIjogW10KfQo=
