import { spawn } from "node:child_process";
import { readFileSync, existsSync } from "node:fs";
import path from "node:path";
import process from "node:process";

function loadDotEnvIntoProcess(filePath) {
  if (!existsSync(filePath)) {
    return;
  }

  const raw = readFileSync(filePath, "utf8");
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) {
      continue;
    }
    const idx = trimmed.indexOf("=");
    if (idx <= 0) {
      continue;
    }
    const key = trimmed.slice(0, idx).trim();
    let value = trimmed.slice(idx + 1).trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
      value = value.slice(1, -1);
    }
    if (!(key in process.env)) {
      process.env[key] = value;
    }
  }
}

async function mintSupabaseToken() {
  const supabaseUrl =
    process.env.SUPABASE_URL ||
    process.env.VITE_SUPABASE_URL ||
    "https://tacxcngpqwlwncqwyjhh.supabase.co";
  const anonKey =
    process.env.SUPABASE_ANON_KEY ||
    process.env.VITE_SUPABASE_ANON_KEY;
  const email = process.env.LOADTEST_EMAIL || "loadtest@example.com";
  const password = process.env.LOADTEST_PASSWORD;

  if (!anonKey) {
    throw new Error(
      "Missing SUPABASE_ANON_KEY (or VITE_SUPABASE_ANON_KEY). Set it in .env, frontend/.env, or your shell."
    );
  }

  const resp = await fetch(`${supabaseUrl}/auth/v1/token?grant_type=password`, {
    method: "POST",
    headers: {
      apikey: anonKey,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ email, password }),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`Supabase login failed (${resp.status}): ${text}`);
  }

  const payload = await resp.json();
  if (!payload?.access_token) {
    throw new Error("Supabase login succeeded but access_token was missing in response.");
  }

  return payload.access_token;
}

async function preflightBackend() {
  const base = process.env.VITE_API_BASE_URL || "http://localhost:8000";
  const url = `${base.replace(/\/$/, "")}/openapi.json`;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 8000);
  try {
    const resp = await fetch(url, { method: "GET", signal: ctrl.signal });
    if (!resp.ok) {
      throw new Error(`Backend probe failed (${resp.status}) at ${url}`);
    }
    console.log(`[e2e-helper] Backend reachable at ${base}`);
  } finally {
    clearTimeout(timer);
  }
}

const repoRoot = process.cwd();
loadDotEnvIntoProcess(path.join(repoRoot, ".env"));
loadDotEnvIntoProcess(path.join(repoRoot, "frontend", ".env"));

let token = process.env.E2E_AUTH_TOKEN;
const frontendUrl = process.env.FRONTEND_URL || "http://localhost:5173";

if (frontendUrl.includes("127.0.0.1")) {
  console.warn("[e2e-helper] FRONTEND_URL uses 127.0.0.1. If STRICT_CORS is enabled, prefer http://localhost:5173.");
}

if (!token) {
  console.log("[e2e-helper] E2E_AUTH_TOKEN not set. Attempting Supabase token mint...");
  try {
    token = await mintSupabaseToken();
    process.env.E2E_AUTH_TOKEN = token;
    console.log("[e2e-helper] Token minted successfully.");
  } catch (err) {
    console.error("[e2e-helper] Failed to mint E2E_AUTH_TOKEN automatically.");
    console.error(`[e2e-helper] ${(err && err.message) || err}`);
    process.exit(1);
  }
}

const tokenPreview = token.length >= 14 ? `${token.slice(0, 7)}...${token.slice(-7)}` : "short-token";

try {
  await preflightBackend();
} catch (err) {
  console.error("[e2e-helper] Backend preflight failed.");
  console.error(`[e2e-helper] ${(err && err.message) || err}`);
  console.error("[e2e-helper] Ensure API is running and VITE_API_BASE_URL is correct before running Playwright.");
  process.exit(1);
}

const env = {
  ...process.env,
  FRONTEND_URL: frontendUrl,
  E2E_AUTH_TOKEN: token,
};

console.log(`[e2e-helper] FRONTEND_URL=${frontendUrl}`);
console.log("[e2e-helper] E2E_AUTH_TOKEN present=true");
console.log(`[e2e-helper] E2E_AUTH_TOKEN preview=${tokenPreview}`);
console.log("[e2e-helper] Running frontend Playwright suite...");

const child = spawn("npm", ["--prefix", "frontend", "run", "e2e"], {
  stdio: "inherit",
  shell: process.platform === "win32",
  env,
});

child.on("exit", (code, signal) => {
  if (signal) {
    console.error(`[e2e-helper] Child process terminated by signal: ${signal}`);
    process.exit(1);
  }
  process.exit(code ?? 1);
});
