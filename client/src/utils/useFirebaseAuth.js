import { useState, useEffect, useRef, useCallback } from 'react';
import {
  createUserWithEmailAndPassword,
  signInWithEmailAndPassword,
  signOut,
  onAuthStateChanged,
  GoogleAuthProvider,
  signInWithPopup,
  updateProfile,
} from 'firebase/auth';
import { auth } from '../firebase/config';
import { exchangeToken, setSessionInvalidHandler } from './api';
import { isJwtExpired } from './jwt';

const TOKEN_KEY = 'backendToken';
const TOKEN_CHECK_INTERVAL_MS = 5 * 60 * 1000;

const FIREBASE_MESSAGES = {
  'auth/email-already-in-use': 'This email is already registered. Try signing in instead.',
  'auth/invalid-email': 'Please enter a valid email address.',
  'auth/weak-password': 'Password is too weak. Use at least 6 characters.',
  'auth/wrong-password': 'Incorrect email or password.',
  'auth/user-not-found': 'Incorrect email or password.',
  'auth/invalid-credential': 'Incorrect email or password.',
  'auth/too-many-requests': 'Too many attempts. Please wait a few minutes and try again.',
  'auth/network-request-failed': 'Network error. Check your internet connection and try again.',
  'auth/popup-closed-by-user': 'The Google sign-in window was closed before finishing.',
  'auth/cancelled-popup-request': 'The Google sign-in window was closed before finishing.',
  'auth/popup-blocked': 'Your browser blocked the Google sign-in popup. Allow popups for this site and try again.',
  'auth/unauthorized-domain': 'This website domain is not authorised for sign-in yet. (Admin: add it in Firebase → Authentication → Settings → Authorized domains.)',
  'auth/user-disabled': 'This account has been disabled.',
};

const friendlyError = (err) => FIREBASE_MESSAGES[err?.code] || err?.message || 'Sign-in failed. Please try again.';

/**
 * Firebase handles identity; the backend issues its own session JWT
 * ("backendToken") in exchange for a Firebase ID token. A user only counts as
 * signed in when BOTH exist — if the exchange fails we sign out of Firebase
 * too, instead of leaving a half-signed-in user whose every API call fails.
 */
export const useFirebaseAuth = () => {
  const [currentUser, setCurrentUser] = useState(null);
  const [backendToken, setBackendToken] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const inflight = useRef(null); // de-dupes concurrent exchanges (login + auth listener)

  const clearSession = useCallback(() => {
    setBackendToken(null);
    localStorage.removeItem(TOKEN_KEY);
  }, []);

  const exchangeForBackendToken = useCallback(async (firebaseUser, { forceRefresh = false } = {}) => {
    if (!firebaseUser) {
      clearSession();
      return null;
    }
    if (inflight.current?.uid === firebaseUser.uid) return inflight.current.promise;

    const promise = (async () => {
      const idToken = await firebaseUser.getIdToken(forceRefresh);
      const token = await exchangeToken(idToken);
      localStorage.setItem(TOKEN_KEY, token);
      setBackendToken(token);
      return token;
    })();
    inflight.current = { uid: firebaseUser.uid, promise };
    try {
      return await promise;
    } finally {
      inflight.current = null;
    }
  }, [clearSession]);

  /** Exchange or, if the backend refuses, sign out so the UI is consistent. */
  const establishSession = useCallback(async (firebaseUser) => {
    try {
      return await exchangeForBackendToken(firebaseUser);
    } catch (err) {
      clearSession();
      // Only a real rejection (401/403) ends the Firebase session. For network
      // errors / 5xx / timeouts keep it, so a reload or retry signs straight in
      // once the server is back.
      if (err?.status === 401 || err?.status === 403) await signOut(auth).catch(() => {});
      const msg = `Could not sign you in: ${err.message}`;
      setError(msg);
      throw new Error(msg);
    }
  }, [exchangeForBackendToken, clearSession]);

  const register = async (email, password, displayName) => {
    setError(null);
    let cred;
    try {
      cred = await createUserWithEmailAndPassword(auth, email, password);
      if (displayName) await updateProfile(cred.user, { displayName });
    } catch (err) {
      const msg = friendlyError(err);
      setError(msg);
      throw new Error(msg);
    }
    // getIdToken(true) so the new displayName is inside the token we exchange.
    await cred.user.getIdToken(true);
    await establishSession(cred.user);
    return cred.user;
  };

  const login = async (email, password) => {
    setError(null);
    let cred;
    try {
      cred = await signInWithEmailAndPassword(auth, email, password);
    } catch (err) {
      const msg = friendlyError(err);
      setError(msg);
      throw new Error(msg);
    }
    await establishSession(cred.user);
    return cred.user;
  };

  const loginWithGoogle = async () => {
    setError(null);
    let result;
    try {
      const provider = new GoogleAuthProvider();
      provider.setCustomParameters({ prompt: 'select_account' });
      result = await signInWithPopup(auth, provider);
    } catch (err) {
      const msg = friendlyError(err);
      setError(msg);
      throw new Error(msg);
    }
    await establishSession(result.user);
    return result.user;
  };

  const logout = useCallback(async () => {
    setError(null);
    clearSession();
    await signOut(auth).catch(() => {});
  }, [clearSession]);

  const refreshBackendToken = useCallback(async () => {
    if (auth.currentUser) await exchangeForBackendToken(auth.currentUser, { forceRefresh: true });
  }, [exchangeForBackendToken]);

  // Firebase session restore / sign-in / sign-out.
  useEffect(() => {
    const unsubscribe = onAuthStateChanged(auth, async (user) => {
      setCurrentUser(user);
      if (user) {
        const cached = localStorage.getItem(TOKEN_KEY);
        if (cached && !isJwtExpired(cached)) {
          setBackendToken(cached);
        } else {
          await establishSession(user).catch(() => {});
        }
      } else {
        clearSession();
      }
      setLoading(false);
    });
    return unsubscribe;
  }, [establishSession, clearSession]);

  // Backend says our session is invalid (expired/rotated secret): try one silent
  // re-exchange; if that fails, sign out with an explanation.
  useEffect(() => {
    setSessionInvalidHandler(async () => {
      if (!auth.currentUser) return;
      try {
        await exchangeForBackendToken(auth.currentUser, { forceRefresh: true });
      } catch {
        await logout();
        setError('Your session has expired. Please sign in again.');
      }
    });
    return () => setSessionInvalidHandler(null);
  }, [exchangeForBackendToken, logout]);

  // Refresh proactively before the backend JWT expires in a long-open tab.
  useEffect(() => {
    if (!currentUser || !backendToken) return undefined;
    const interval = setInterval(() => {
      if (isJwtExpired(backendToken, 10 * 60)) {
        exchangeForBackendToken(currentUser).catch(() => {});
      }
    }, TOKEN_CHECK_INTERVAL_MS);
    return () => clearInterval(interval);
  }, [currentUser, backendToken, exchangeForBackendToken]);

  return {
    currentUser,
    backendToken,
    loading,
    error,
    clearError: () => setError(null),
    register,
    login,
    loginWithGoogle,
    logout,
    refreshBackendToken,
  };
};
