/**
 * Cross-browser API shim.
 * - Firefox: native `browser` object is already Promise-based.
 * - Chrome/Edge/Brave/Opera: use `chrome` with callback → Promise wrappers.
 */

// Detect runtime: Firefox exposes `browser`, Chromium exposes `chrome`.
const _browser =
  typeof browser !== "undefined" ? browser :
  typeof chrome  !== "undefined" ? chrome  :
  null;

export { _browser as browser };

// ─── Thin Promise wrappers ────────────────────────────────────────────────────

export function storageGet(keys) {
  if (!_browser?.storage?.local) return Promise.resolve({});
  // Firefox browser.storage is already Promise-based
  if (typeof browser !== "undefined") return _browser.storage.local.get(keys);
  // Chrome uses callbacks
  return new Promise((resolve) => {
    _browser.storage.local.get(keys, (result) => resolve(result || {}));
  });
}

export function storageSet(items) {
  if (!_browser?.storage?.local) return Promise.resolve();
  if (typeof browser !== "undefined") return _browser.storage.local.set(items);
  return new Promise((resolve) => {
    _browser.storage.local.set(items, () => resolve());
  });
}

export function storageRemove(keys) {
  if (!_browser?.storage?.local) return Promise.resolve();
  if (typeof browser !== "undefined") return _browser.storage.local.remove(keys);
  return new Promise((resolve) => {
    _browser.storage.local.remove(keys, () => resolve());
  });
}

export function onStorageChanged(callback) {
  _browser?.storage?.onChanged?.addListener(callback);
  return () => {
    _browser?.storage?.onChanged?.removeListener?.(callback);
  };
}

export function getLastError() {
  return _browser?.runtime?.lastError?.message || null;
}

export function tabsQuery(queryInfo) {
  if (!_browser?.tabs) return Promise.resolve([]);
  if (typeof browser !== "undefined") return _browser.tabs.query(queryInfo);
  return new Promise((resolve) => {
    _browser.tabs.query(queryInfo, (tabs) => resolve(tabs || []));
  });
}

export default _browser;
