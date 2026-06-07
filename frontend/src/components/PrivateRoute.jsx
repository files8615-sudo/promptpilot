/**
 * PrivateRoute — Redirects unauthenticated users to the home page
 * and opens the auth modal so they can sign in.
 *
 * Usage:
 *   <Route element={<PrivateRoute />}>
 *     <Route path="analytics" element={<Analytics />} />
 *   </Route>
 *
 * While the auth state is still loading (initial page load) we show a
 * spinner so we don't flash the redirect before the session is resolved.
 */
import React from 'react';
import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';

const PrivateRoute = () => {
  const { isAuthenticated, loading } = useAuth();
  const location = useLocation();

  // While Supabase is resolving the initial session, hold the render.
  if (loading) {
    return (
      <div className="flex items-center justify-center py-20" data-testid="auth-loading">
        <div className="h-8 w-8 animate-spin rounded-full border-b-2 border-indigo-600" />
      </div>
    );
  }

  // Authenticated — render the requested child route.
  if (isAuthenticated) {
    return <Outlet />;
  }

  // Not authenticated — redirect to home, preserving the attempted URL
  // so we can resume after login if needed.
  return <Navigate to="/" state={{ from: location, requireLogin: true }} replace />;
};

export default PrivateRoute;
