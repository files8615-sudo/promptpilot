import React, { createContext, useContext, useState, useEffect } from 'react';
import { supabase, supabaseConfigError, isSupabaseConfigured } from '../supabaseClient';
import { clearAccessToken, setAccessToken, authHeaders } from '../lib/authToken';

const AuthContext = createContext();

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};

export const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(null);
  const [session, setSession] = useState(null);
  const [loading, setLoading] = useState(true);
  const [configError] = useState(isSupabaseConfigured ? '' : supabaseConfigError);

  useEffect(() => {
    const e2eToken = localStorage.getItem('auth_token');
    // Restore local dev session ONLY in development builds or when running E2E tests
    if (import.meta.env.DEV || e2eToken) {
      const localSessionStr = localStorage.getItem('local_dev_session');
      let localSession = null;
      if (localSessionStr) {
        try {
          localSession = JSON.parse(localSessionStr);
        } catch (e) {
          localStorage.removeItem('local_dev_session');
        }
      } else if (e2eToken) {
        localSession = {
          access_token: e2eToken,
          user: { id: 'e2e-test-user', email: 'test@example.com' }
        };
      }

      if (localSession?.access_token && localSession?.user) {
        setAccessToken(localSession.access_token);
        setSession(localSession);
        setUser(localSession.user);
        setLoading(false);
        console.log('[Auth] Restored dev/E2E session');
        return () => {};
      }
    }

    if (!supabase) {
      setSession(null);
      setUser(null);
      setLoading(false);
      return () => {};
    }

    // Get initial session
    supabase.auth.getSession().then(({ data: { session } }) => {
      setAccessToken(session?.access_token);
      setSession(session);
      setUser(session?.user || null);
      setLoading(false);
    }).catch(err => {
      console.warn("Supabase getSession failed, continuing without active session:", err);
      setLoading(false);
    });

    // Listen for auth changes — always update state regardless of event type
    // (handles SIGNED_IN, SIGNED_OUT, TOKEN_REFRESHED, etc.)
    let subscription = null;
    try {
      const authChangeRes = supabase.auth.onAuthStateChange((_event, session) => {
        if (session) {
          // Real Supabase session → clear any dev override
          localStorage.removeItem('local_dev_session');
        }
        // Always update regardless of null (SIGNED_OUT) or value (SIGNED_IN)
        setAccessToken(session?.access_token ?? null);
        setSession(session);
        setUser(session?.user ?? null);
        setLoading(false);
      });
      subscription = authChangeRes?.data?.subscription;
    } catch (err) {
      console.warn('Supabase onAuthStateChange failed:', err);
    }

    return () => {
      if (subscription) subscription.unsubscribe();
    };
  }, []);

  const login = async (email, password) => {
    if (!supabase) {
      return { success: false, error: configError || 'Authentication is not configured.' };
    }
    try {
      const { data, error } = await supabase.auth.signInWithPassword({
        email,
        password,
      });
      if (error) throw error;
      return { success: true };
    } catch (error) {
      return { success: false, error: error.message };
    }
  };

  const loginWithGoogle = async () => {
    if (!supabase) {
      return { success: false, error: configError || 'Authentication is not configured.' };
    }
    try {
      const { data, error } = await supabase.auth.signInWithOAuth({
        provider: 'google',
      });
      if (error) throw error;
      return { success: true };
    } catch (error) {
      return { success: false, error: error.message };
    }
  };

  const register = async (email, password) => {
    if (!supabase) {
      return { success: false, error: configError || 'Authentication is not configured.' };
    }
    try {
      const { data, error } = await supabase.auth.signUp({
        email,
        password,
      });
      if (error) throw error;
      return { success: true };
    } catch (error) {
      return { success: false, error: error.message };
    }
  };

  const logout = async () => {
    // Clear in-memory token immediately so no further authenticated requests fire
    clearAccessToken();
    localStorage.removeItem('local_dev_session');
    localStorage.removeItem('auth_token');
    setSession(null);
    setUser(null);
    if (!supabase) return;
    try {
      await supabase.auth.signOut();
    } catch (err) {
      console.warn('Supabase signOut failed:', err);
    }
  };

  const getAuthHeaders = () => {
    return authHeaders();
  };
  const value = {
    user,
    session,
    loading,
    configError,
    login,
    loginWithGoogle,
    register,
    logout,
    getAuthHeaders,
    isAuthenticated: !!user
  };

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
};
