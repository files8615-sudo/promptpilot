import { createClient } from "@supabase/supabase-js";

const supabaseUrl = import.meta.env.VITE_SUPABASE_URL;
const supabaseAnonKey = import.meta.env.VITE_SUPABASE_ANON_KEY;
const hasSupabaseConfig = Boolean(supabaseUrl && supabaseAnonKey);
export const authConfigError = hasSupabaseConfig
  ? ""
  : "Missing Supabase env. Set VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY in extension/.env, then rebuild.";

const chromeStorageAdapter = {
  getItem: (key) => {
    if (typeof chrome === "undefined" || !chrome.storage) return Promise.resolve(null);
    return new Promise((resolve) => {
      chrome.storage.local.get(key, (res) => resolve(res[key] || null));
    });
  },
  setItem: (key, value) => {
    if (typeof chrome === "undefined" || !chrome.storage) return Promise.resolve();
    return new Promise((resolve) => chrome.storage.local.set({ [key]: value }, resolve));
  },
  removeItem: (key) => {
    if (typeof chrome === "undefined" || !chrome.storage) return Promise.resolve();
    return new Promise((resolve) => chrome.storage.local.remove(key, resolve));
  },
};

export const supabase = hasSupabaseConfig
  ? createClient(supabaseUrl, supabaseAnonKey, {
      auth: {
        storage: chromeStorageAdapter,
        persistSession: true,
        autoRefreshToken: true,
        detectSessionInUrl: false,
      },
    })
  : null;

let cachedSession = null;

if (supabase) {
  supabase.auth.onAuthStateChange((event, session) => {
    cachedSession = session;
    const token = session?.access_token || null;
    if (typeof chrome !== "undefined" && chrome.storage) {
      chrome.storage.local.set({ pi_access_token: token });
    }
  });
}

export async function signIn(email, password) {
  if (!supabase) throw new Error(authConfigError);
  const { data, error } = await supabase.auth.signInWithPassword({ email, password });
  if (error) throw error;
  return data.session;
}

export async function signUp(email, password) {
  if (!supabase) throw new Error(authConfigError);
  const { data, error } = await supabase.auth.signUp({ email, password });
  if (error) throw error;
  return data.session;
}

export async function signInWithGoogle() {
  if (!supabase) throw new Error(authConfigError);

  const redirectUrl = typeof chrome !== 'undefined' && chrome.identity 
    ? chrome.identity.getRedirectURL()
    : window.location.origin;

  const { data, error } = await supabase.auth.signInWithOAuth({
    provider: 'google',
    options: {
      redirectTo: redirectUrl,
      skipBrowserRedirect: true,
    }
  });

  if (error) throw error;
  if (!data?.url) throw new Error("No OAuth URL returned");

  if (typeof chrome !== 'undefined' && chrome.identity) {
    const callbackUrl = await new Promise((resolve, reject) => {
      chrome.identity.launchWebAuthFlow({
        url: data.url,
        interactive: true
      }, (url) => {
        if (chrome.runtime.lastError) reject(new Error(chrome.runtime.lastError.message));
        else resolve(url);
      });
    });
    
    if (!callbackUrl) throw new Error("Google Sign-in was cancelled");

    const hash = new URL(callbackUrl).hash.substring(1);
    const params = new URLSearchParams(hash);
    const access_token = params.get('access_token');
    const refresh_token = params.get('refresh_token');

    if (access_token && refresh_token) {
      const { error: sessionError } = await supabase.auth.setSession({
        access_token,
        refresh_token
      });
      if (sessionError) throw sessionError;
      return await refreshAndGetSession();
    } else {
      throw new Error("Failed to parse tokens from Google Auth callback");
    }
  } else {
    window.location.href = data.url;
  }
}

export async function signOut() {
  if (!supabase) return;
  await supabase.auth.signOut();
}

export async function refreshAndGetSession() {
  if (!supabase) return null;
  const { data, error } = await supabase.auth.getSession();
  if (error || !data.session) return null;
  return data.session;
}

export function getInMemorySession() {
  return cachedSession;
}
