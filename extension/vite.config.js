import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const browser = process.env.BROWSER || "chrome";

/**
 * Popup build — React SPA compiled as standard ES module bundle.
 * Content script is built separately via vite.content.config.js.
 */
export default defineConfig({
  plugins: [react()],
  define: {
    __BROWSER__: JSON.stringify(browser)
  },
  build: {
    outDir: `dist-${browser}`,
    emptyOutDir: true,
    rollupOptions: {
      input: {
        popup: "popup.html"
      },
      output: {
        entryFileNames: "[name].js",
        chunkFileNames: "chunks/[name]-[hash].js",
        assetFileNames: "assets/[name]-[hash].[ext]",
        manualChunks(id) {
          if (id.includes('node_modules/react/') || id.includes('node_modules/react-dom/') || id.includes('node_modules/zustand/')) {
            return 'vendor';
          }
        }
      }
    }
  }
});


