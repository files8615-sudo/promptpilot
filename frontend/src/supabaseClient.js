import { createClient } from '@supabase/supabase-js';

const supabaseUrl = import.meta.env.VITE_SUPABASE_URL;
const supabaseAnonKey = import.meta.env.VITE_SUPABASE_ANON_KEY;

const isUrlPlaceholder = !supabaseUrl || !supabaseUrl.startsWith('http');
const isKeyPlaceholder = !supabaseAnonKey || supabaseAnonKey.includes('your_');

export const isSupabaseConfigured = !isUrlPlaceholder && !isKeyPlaceholder;
export const supabaseConfigError = isSupabaseConfigured
  ? ''
  : 'Supabase is not configured. Set VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY in frontend/.env and restart the frontend.';

if (!isSupabaseConfigured) {
  console.error(`CRITICAL: ${supabaseConfigError}`);
}

export const supabase = isSupabaseConfigured
  ? createClient(supabaseUrl, supabaseAnonKey, {
      auth: {
        persistSession: false,
        autoRefreshToken: true,
        detectSessionInUrl: true,
      },
    })
  : null;
