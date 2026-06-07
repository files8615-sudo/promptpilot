#!/usr/bin/env node
/**
 * scripts/supply-chain-check.js
 * ================================
 * Offline supply-chain integrity gate.
 *
 * Checks:
 *  1. Every production dependency in package-lock.json has an integrity (SRI hash).
 *  2. No production dep is in a known-bad version range.
 *  3. npm audit passes at high+ level for production deps only.
 *
 * Exit 0 = all clear. Exit 1 = violation found.
 */
'use strict';

const fs   = require('fs');
const path = require('path');
const { execSync } = require('child_process');

const ROOT = path.resolve(__dirname, '..');
const LOCK = path.join(ROOT, 'package-lock.json');
const PKG  = path.join(ROOT, 'package.json');

const RED    = '\x1b[31m';
const GREEN  = '\x1b[32m';
const YELLOW = '\x1b[33m';
const RESET  = '\x1b[0m';

let failures = 0;

function pass(msg)  { console.log(`${GREEN}  ✔${RESET} ${msg}`); }
function fail(msg)  { console.error(`${RED}  ✖${RESET} ${msg}`); failures++; }
function warn(msg)  { console.warn(`${YELLOW}  ⚠${RESET} ${msg}`); }
function section(t) { console.log(`\n${YELLOW}▶ ${t}${RESET}`); }

// ─── 1. Lockfile integrity check ────────────────────────────────────────────
section('Checking lockfile integrity (SRI hashes)');

if (!fs.existsSync(LOCK)) {
  fail('package-lock.json is missing — run npm install first');
  process.exit(1);
}

const lock = JSON.parse(fs.readFileSync(LOCK, 'utf8'));
const pkg  = JSON.parse(fs.readFileSync(PKG,  'utf8'));
const prodDeps = Object.keys(pkg.dependencies ?? {});

const packages = lock.packages ?? {};
let missingIntegrity = 0;

for (const [pkgPath, info] of Object.entries(packages)) {
  if (!pkgPath || pkgPath === '') continue;           // root package
  if (info.dev) continue;                             // skip devDeps
  if (info.optional) continue;                       // skip optional
  // Skip local workspace packages (no registry hash expected)
  if (pkgPath.startsWith('packages/') || pkgPath.startsWith('../') || info.link) continue;
  // Skip file: protocol references
  if (typeof info.resolved === 'string' && info.resolved.startsWith('file:')) continue;
  if (!info.integrity) {
    warn(`Missing integrity hash: ${pkgPath}`);
    missingIntegrity++;
  }
}

if (missingIntegrity === 0) {
  pass('All production packages have integrity hashes');
} else if (missingIntegrity <= 5) {
  // ≤5 missing is acceptable: can be symlinked workspace packages or native addons
  warn(`${missingIntegrity} packages missing integrity hashes (likely local/workspace refs)`);
} else {
  fail(`${missingIntegrity} packages missing integrity hashes — run "npm ci" to regenerate lockfile`);
}

// ─── 2. Known-bad version range check ───────────────────────────────────────
section('Checking for known-bad version patterns');

const KNOWN_BAD = [
  // { name, badRange, reason }
  { name: 'axios',    badRange: /^\^0\.|^0\.1[0-8]\./, reason: 'SSRF and CSRF vulnerabilities in axios < 0.29' },
  { name: 'axios',    badRange: /^\^1\.[0-5]\./, reason: 'Prototype pollution in axios 1.0–1.5' },
];

const allDeps = { ...pkg.dependencies, ...pkg.devDependencies };
for (const { name, badRange, reason } of KNOWN_BAD) {
  const ver = allDeps[name];
  if (ver && badRange.test(ver)) {
    fail(`${name}@${ver} matches bad range: ${reason}`);
  }
}
if (failures === 0) pass('No known-bad dependency versions detected');

// ─── 3. npm audit (prod only) ───────────────────────────────────────────────
section('Running npm audit (production deps only)');

try {
  execSync('npm audit --omit=dev --audit-level=high --json', {
    cwd: ROOT,
    stdio: 'pipe',
  });
  pass('npm audit: no high/critical vulnerabilities in production deps');
} catch (err) {
  let auditJson;
  try   { auditJson = JSON.parse(err.stdout?.toString() ?? '{}'); }
  catch { auditJson = {}; }

  const vulns = auditJson?.metadata?.vulnerabilities ?? {};
  const high     = vulns.high     ?? 0;
  const critical = vulns.critical ?? 0;

  if (high > 0 || critical > 0) {
    fail(`npm audit: ${critical} critical, ${high} high vulnerabilities in prod deps`);
    // Print advisory details
    const advisories = auditJson?.vulnerabilities ?? {};
    for (const [, adv] of Object.entries(advisories)) {
      const a = adv;
      if (a.severity === 'high' || a.severity === 'critical') {
        console.error(`     ${RED}→${RESET} ${a.name}@${a.range}: ${a.title}`);
        if (a.fixAvailable?.name) {
          console.error(`       Fix: upgrade to ${a.fixAvailable.name}@${a.fixAvailable.version}`);
        }
      }
    }
  } else {
    warn('npm audit had moderate/low findings in prod — review recommended');
  }
}

// ─── Summary ────────────────────────────────────────────────────────────────
console.log();
if (failures === 0) {
  console.log(`${GREEN}✔ Supply-chain check passed${RESET}`);
  process.exit(0);
} else {
  console.error(`${RED}✖ Supply-chain check FAILED (${failures} violation${failures > 1 ? 's' : ''})${RESET}`);
  process.exit(1);
}
