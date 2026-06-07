import { defineConfig } from "vite";

const browser = process.env.BROWSER || "chrome";

/**
 * Content-script build configuration.
 * Format MUST be "iife" — Chrome (and Firefox) content scripts cannot use
 * runtime ES module imports. Everything is inlined into a single file.
 */
export default defineConfig({
  define: {
    __BROWSER__: JSON.stringify(browser)
  },
  build: {
    outDir: `dist-${browser}`,
    emptyOutDir: false,          // popup build already ran; don't wipe it
    lib: {
      entry: "src/content/index.js",
      name: "PromptIntelligence",
      formats: ["iife"],
      fileName: () => "content.js"
    },
    rollupOptions: {
      output: {
        inlineDynamicImports: true  // keep everything in one file
      }
    }
  }
});
