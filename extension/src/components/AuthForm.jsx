import { useState } from "react";

export default function AuthForm({ mode, busy, onSubmit, onGoogleAuth, onToggleMode }) {
  const [email, setEmail]       = useState("");
  const [password, setPassword] = useState("");
  const isLogin = mode === "login";

  function handleSubmit(event) {
    event.preventDefault();
    onSubmit({ email: email.trim(), password });
  }

  return (
    <div className="auth-card animate-in">
      <h2 className="auth-card__title">
        {isLogin ? "Sign In" : "Create Account"}
      </h2>

      <form style={{ display: "flex", flexDirection: "column", gap: "9px" }} onSubmit={handleSubmit}>
        <input
          type="email"
          placeholder="Email address"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          required
          autoComplete="email"
        />

        <input
          type="password"
          placeholder="Password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
          autoComplete={isLogin ? "current-password" : "new-password"}
        />

        <button type="submit" disabled={busy}>
          {busy ? (
            <><span className="spinner" />{isLogin ? "Signing in…" : "Creating account…"}</>
          ) : (
            isLogin ? "✦ Sign In" : "✦ Create Account"
          )}
        </button>

        {onGoogleAuth && (
          <button 
            type="button" 
            style={{ 
              background: '#fff', 
              color: '#333', 
              display: 'flex', 
              alignItems: 'center', 
              justifyContent: 'center', 
              gap: '8px', 
              border: '1px solid #ccc' 
            }} 
            onClick={onGoogleAuth} 
            disabled={busy}
          >
            <svg width="18" height="18" viewBox="0 0 24 24">
              <path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z"/>
              <path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"/>
              <path fill="#FBBC05" d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z"/>
              <path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z"/>
            </svg>
            Continue with Google
          </button>
        )}

        <button type="button" className="secondary" onClick={onToggleMode} disabled={busy}>
          {isLogin ? "No account? Register free" : "Already have an account? Sign in"}
        </button>
      </form>
    </div>
  );
}
