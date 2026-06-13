/**
 * A secure storage wrapper that uses sessionStorage for the web application
 * to prevent persistent credential and state leakage on shared machines.
 * Provides a synchronous API compatible with localStorage usage patterns.
 */

class SecureStorage {
  getItem(key) {
    try {
      if (typeof window !== 'undefined' && window.sessionStorage) {
        return window.sessionStorage.getItem(key);
      }
      return null;
    } catch (err) {
      console.warn('SecureStorage: Unable to read from sessionStorage', err);
      return null;
    }
  }

  setItem(key, value) {
    try {
      if (typeof window !== 'undefined' && window.sessionStorage) {
        window.sessionStorage.setItem(key, value);
      }
    } catch (err) {
      console.warn('SecureStorage: Unable to write to sessionStorage', err);
    }
  }

  removeItem(key) {
    try {
      if (typeof window !== 'undefined' && window.sessionStorage) {
        window.sessionStorage.removeItem(key);
      }
    } catch (err) {
      console.warn('SecureStorage: Unable to remove from sessionStorage', err);
    }
  }
}

export const secureStorage = new SecureStorage();
