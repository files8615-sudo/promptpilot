#!/usr/bin/env node
/**
 * scripts/integrity.js
 * ─────────────────────
 * Generates SHA-256 checksums for all built artefacts and writes
 * them to dist/checksums.sha256.txt for release attestation.
 *
 * Also validates that dist/extension.js exists and is non-empty
 * before the VSIX is packaged.
 *
 * Usage:
 *   node scripts/integrity.js                    # checksums only
 *   node scripts/integrity.js --verify foo.vsix  # verify VSIX hash
 */
'use strict';

const fs   = require('fs');
const path = require('path');
const crypto = require('crypto');

const ROOT = path.resolve(__dirname, '..');
const DIST = path.join(ROOT, 'dist');
const OUT  = path.join(DIST, 'checksums.sha256.txt');

// ─── helpers ─────────────────────────────────────────────────────────────────

function sha256File(filePath) {
  const buf = fs.readFileSync(filePath);
  return crypto.createHash('sha256').update(buf).digest('hex');
}

function formatSize(bytes) {
  if (bytes < 1024)       { return `${bytes} B`; }
  if (bytes < 1024 * 1024) { return `${(bytes / 1024).toFixed(1)} KB`; }
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}

// ─── validate dist/ ──────────────────────────────────────────────────────────

const extJs = path.join(DIST, 'extension.js');
if (!fs.existsSync(extJs)) {
  console.error('❌  dist/extension.js not found. Run `npm run build:prod` first.');
  process.exit(1);
}

const extStat = fs.statSync(extJs);
if (extStat.size === 0) {
  console.error('❌  dist/extension.js is empty. Build may have failed.');
  process.exit(1);
}

// Warn if bundle is suspiciously large (> 3 MB signals something was over-bundled)
if (extStat.size > 3 * 1024 * 1024) {
  console.warn(`⚠️   dist/extension.js is ${formatSize(extStat.size)} — consider auditing bundle size.`);
}

// ─── find artefacts ──────────────────────────────────────────────────────────

const artefacts = [];

// All files in dist/
for (const name of fs.readdirSync(DIST)) {
  const p = path.join(DIST, name);
  if (fs.statSync(p).isFile()) {
    artefacts.push(p);
  }
}

// Any .vsix in root
for (const name of fs.readdirSync(ROOT)) {
  if (name.endsWith('.vsix')) {
    artefacts.push(path.join(ROOT, name));
  }
}

// ─── generate checksums ──────────────────────────────────────────────────────

const lines = [`# Universal AI Extension — Artefact Integrity Checksums`, `# Generated: ${new Date().toISOString()}`, ``];

console.log('\n📦  Artefact Integrity Report\n' + '─'.repeat(60));

for (const p of artefacts) {
  const hash = sha256File(p);
  const rel  = path.relative(ROOT, p);
  const size = formatSize(fs.statSync(p).size);
  lines.push(`${hash}  ${rel}`);
  console.log(`  SHA-256  ${hash}`);
  console.log(`  File     ${rel}  (${size})\n`);
}

fs.writeFileSync(OUT, lines.join('\n') + '\n', 'utf8');
console.log(`✅  Checksums written to ${path.relative(ROOT, OUT)}`);

// ─── --verify mode ───────────────────────────────────────────────────────────

const verifyIdx = process.argv.indexOf('--verify');
if (verifyIdx !== -1) {
  const target = process.argv[verifyIdx + 1];
  if (!target) {
    console.error('❌  --verify requires a file path argument');
    process.exit(1);
  }
  const targetPath = path.resolve(target);
  const actual     = sha256File(targetPath);
  const rel        = path.relative(ROOT, targetPath);
  const checksumsText = fs.existsSync(OUT) ? fs.readFileSync(OUT, 'utf8') : '';
  const expected   = checksumsText
    .split('\n')
    .filter(l => !l.startsWith('#') && l.includes(rel))
    .map(l => l.split('  ')[0])
    [0];

  if (!expected) {
    console.error(`❌  No checksum found for ${rel} in ${path.relative(ROOT, OUT)}`);
    process.exit(1);
  }

  if (actual !== expected) {
    console.error(`❌  Integrity check FAILED for ${rel}`);
    console.error(`    Expected: ${expected}`);
    console.error(`    Actual:   ${actual}`);
    process.exit(1);
  }

  console.log(`✅  Integrity verified: ${rel}`);
}
