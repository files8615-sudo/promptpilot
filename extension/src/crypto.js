/**
 * src/crypto.js — Enterprise AES-GCM Encryption Layer
 * =====================================================
 * Upgrade from session-volatile key to a device-derived, install-persistent key.
 *
 * KEY DERIVATION:
 *   - Salt: per-install random 16-byte value, stored in chrome.storage.local
 *   - Master key: PBKDF2(password=extensionId, salt, 100_000 iter, SHA-256) → AES-256-GCM
 *   - Key is non-extractable, stored as CryptoKey in memory (lazy-derived)
 *
 * ENCRYPTION:
 *   - Algorithm: AES-256-GCM
 *   - Nonce: 96-bit random IV per operation (never reused)
 *   - Output: Base64( [IV:12] || [Ciphertext] )
 *
 * USAGE:
 *   import { encrypt, decrypt, encryptObject, decryptObject } from './crypto.js';
 */

const ALGO           = 'AES-GCM';
const KEY_LEN        = 256;
const IV_BYTES       = 12;
const PBKDF2_ITERS   = 100_000;
const SALT_KEY       = 'pi_install_salt';

let _derivedKey = null;

// ── Salt Management ───────────────────────────────────────────────────────────

async function _getOrCreateSalt() {
  if (typeof chrome === 'undefined' || !chrome.storage) {
    // Fallback for non-extension environments (e.g., unit tests)
    return new Uint8Array(16).fill(0x42);
  }
  const result = await new Promise(resolve =>
    chrome.storage.local.get(SALT_KEY, r => resolve(r || {}))
  );
  if (result[SALT_KEY]) {
    return Uint8Array.from(atob(result[SALT_KEY]), c => c.charCodeAt(0));
  }
  const salt = crypto.getRandomValues(new Uint8Array(16));
  await new Promise(resolve =>
    chrome.storage.local.set({ [SALT_KEY]: btoa(String.fromCharCode(...salt)) }, resolve)
  );
  return salt;
}

// ── Key Derivation ────────────────────────────────────────────────────────────

async function _deriveKey() {
  if (_derivedKey) return _derivedKey;

  const salt = await _getOrCreateSalt();

  // Use the extension ID as the password material — unique per install origin
  const password = (typeof chrome !== 'undefined' && chrome.runtime?.id)
    ? chrome.runtime.id
    : 'pi-default-extension-key';

  const keyMaterial = await crypto.subtle.importKey(
    'raw',
    new TextEncoder().encode(password),
    { name: 'PBKDF2' },
    false,
    ['deriveKey']
  );

  _derivedKey = await crypto.subtle.deriveKey(
    { name: 'PBKDF2', salt, iterations: PBKDF2_ITERS, hash: 'SHA-256' },
    keyMaterial,
    { name: ALGO, length: KEY_LEN },
    false,          // NOT extractable
    ['encrypt', 'decrypt']
  );

  return _derivedKey;
}

// ── Public Encrypt / Decrypt ──────────────────────────────────────────────────

/**
 * Encrypt a plaintext string.
 * @param {string} plaintext
 * @returns {Promise<string>} JSON stringified envelope { v, kid, iv, data }
 */
export async function encrypt(plaintext) {
  const key = await _deriveKey();
  const iv  = crypto.getRandomValues(new Uint8Array(IV_BYTES));
  const buf = await crypto.subtle.encrypt(
    { name: ALGO, iv },
    key,
    new TextEncoder().encode(plaintext)
  );
  
  const envelope = {
    v: 1,
    kid: 'pbkdf2-aesgcm-v1',
    iv: btoa(String.fromCharCode(...iv)),
    data: btoa(String.fromCharCode(...new Uint8Array(buf)))
  };
  return JSON.stringify(envelope);
}

/**
 * Decrypt a ciphertext blob (supports JSON envelope or legacy Base64).
 * @param {string} ciphertext
 * @returns {Promise<string|null>}
 */
export async function decrypt(ciphertext) {
  try {
    const key = await _deriveKey();
    
    // Sniff for JSON envelope format
    if (ciphertext.startsWith('{')) {
      const env = JSON.parse(ciphertext);
      if (env.v === 1 && env.kid === 'pbkdf2-aesgcm-v1') {
        const iv = Uint8Array.from(atob(env.iv), c => c.charCodeAt(0));
        const data = Uint8Array.from(atob(env.data), c => c.charCodeAt(0));
        const dec = await crypto.subtle.decrypt({ name: ALGO, iv }, key, data);
        return new TextDecoder().decode(dec);
      }
      throw new Error(`Unsupported crypto envelope v=${env.v} kid=${env.kid}`);
    }

    // Legacy raw Base64 format fallback
    const raw  = Uint8Array.from(atob(ciphertext), c => c.charCodeAt(0));
    const iv   = raw.slice(0, IV_BYTES);
    const data = raw.slice(IV_BYTES);
    const dec  = await crypto.subtle.decrypt({ name: ALGO, iv }, key, data);
    return new TextDecoder().decode(dec);
  } catch (err) {
    console.warn('[Crypto] Decryption failed:', err.message);
    throw err; // Throw instead of returning null so authBroker can detect corruption
  }
}

/**
 * Encrypt a JSON-serializable object.
 * @param {object} obj
 * @returns {Promise<string>}
 */
export async function encryptObject(obj) {
  return encrypt(JSON.stringify(obj));
}

/**
 * Decrypt and JSON-parse an object from a ciphertext blob.
 * @param {string} ciphertext
 * @returns {Promise<object|null>}
 */
export async function decryptObject(ciphertext) {
  const plain = await decrypt(ciphertext);
  return plain ? JSON.parse(plain) : null;
}

/**
 * Wipe the in-memory derived key (e.g., on sign-out).
 * Next encrypt/decrypt call will re-derive from the persisted salt.
 */
export function evictKey() {
  _derivedKey = null;
}
