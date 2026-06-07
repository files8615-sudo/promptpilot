/**
 * Post-build: writes manifest to dist with version + content-script matches from one place.
 * Usage: node scripts/copy-manifest.js [chrome|firefox]
 */
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

/** Aligned with src/content/config.js MODEL_HOST_PATTERNS + local dev pages. */
const CONTENT_SCRIPT_MATCHES = [
  "https://chatgpt.com/*",
  "https://*.chatgpt.com/*",
  "https://claude.ai/*",
  "https://*.claude.ai/*",
  "https://gemini.google.com/*",
  "https://copilot.microsoft.com/*",
  "https://*.copilot.microsoft.com/*",
  "https://perplexity.ai/*",
  "https://www.perplexity.ai/*",
  "https://poe.com/*",
  "https://character.ai/*"
];

const browser = process.argv[2] || "chrome";
const distDir = path.join(root, `dist-${browser}`);
const publicDir = path.join(root, "public");

const pkg = JSON.parse(fs.readFileSync(path.join(root, "package.json"), "utf8"));
const version = pkg.version || "0.0.0";

const manifestSrc =
  browser === "firefox"
    ? path.join(publicDir, "manifest.firefox.json")
    : path.join(publicDir, "manifest.json");

const manifest = JSON.parse(fs.readFileSync(manifestSrc, "utf8"));
manifest.version = version;
if (manifest.content_scripts?.[0]) {
  manifest.content_scripts[0].matches = CONTENT_SCRIPT_MATCHES;
}
if (browser === "firefox" && Array.isArray(manifest.permissions)) {
  manifest.permissions = manifest.permissions.filter((p) => p !== "https://*/*");
  CONTENT_SCRIPT_MATCHES.forEach((match) => {
    if (!manifest.permissions.includes(match)) {
      manifest.permissions.push(match);
    }
  });
}

fs.writeFileSync(path.join(distDir, "manifest.json"), JSON.stringify(manifest, null, 2) + "\n", "utf8");

const cssSrc = path.join(publicDir, "content.css");
if (fs.existsSync(cssSrc)) {
  fs.copyFileSync(cssSrc, path.join(distDir, "content.css"));
}

const bgSrc = path.join(publicDir, "background.js");
if (fs.existsSync(bgSrc)) {
  fs.copyFileSync(bgSrc, path.join(distDir, "background.js"));
}

const iconsSrc = path.join(publicDir, "icons");
const iconsDst = path.join(distDir, "icons");
if (fs.existsSync(iconsSrc)) {
  if (!fs.existsSync(iconsDst)) fs.mkdirSync(iconsDst, { recursive: true });
  fs.readdirSync(iconsSrc).forEach((file) => {
    fs.copyFileSync(path.join(iconsSrc, file), path.join(iconsDst, file));
  });
}

console.log(`✅  [${browser}] manifest v${version} + assets -> dist-${browser}/`);
