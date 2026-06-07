import { storageGet, storageSet, storageRemove } from "./browser";

const hasExtStorage =
  (typeof browser !== "undefined" && browser?.storage?.local) ||
  (typeof chrome  !== "undefined" && chrome?.storage?.local);

export async function getStoredValue(key) {
  if (hasExtStorage) {
    const result = await storageGet([key]);
    return result?.[key] ?? null;
  }
  console.warn("[PI] Extension storage unavailable — cannot retrieve key:", key);
  return null;
}

export async function setStoredValue(key, value) {
  if (hasExtStorage) {
    await storageSet({ [key]: value });
    return;
  }
  console.warn("[PI] Cannot persist — no secure storage available");
}

export async function removeStoredValue(key) {
  if (hasExtStorage) {
    await storageRemove([key]);
    return;
  }
  // no-op — localStorage not used for security reasons
}
