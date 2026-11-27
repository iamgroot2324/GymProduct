"use client";

import { describeError, type MeResponse, type Membership } from "@gymnexus/api-client";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { api, endSession, hasSessionHint, onSessionEnded, refreshSession, startSession } from "@/lib/api";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated";

interface AuthContextValue {
  status: AuthStatus;
  me: MeResponse | null;
  /** Set when the API could not be reached while restoring the session. */
  connectionError: string | null;
  /** The gym the user is currently working in (a UI preference; the API re-checks access). */
  activeMembership: Membership | null;
  selectGym: (gymId: string) => void;
  login: (email: string, password: string) => Promise<void>;
  register: (fullName: string, email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  /** Re-fetch the profile/memberships (e.g. after onboarding or accepting an invite). */
  reload: () => Promise<MeResponse>;
}

const AuthContext = createContext<AuthContextValue | null>(null);
const ACTIVE_GYM_KEY = "gymnexus.activeGymId";

function readStoredGymId(): string | null {
  try {
    return window.localStorage.getItem(ACTIVE_GYM_KEY);
  } catch {
    return null; // storage unavailable (private mode, blocked cookies)
  }
}

function storeGymId(gymId: string | null): void {
  try {
    if (gymId) window.localStorage.setItem(ACTIVE_GYM_KEY, gymId);
    else window.localStorage.removeItem(ACTIVE_GYM_KEY);
  } catch {
    // ignore
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [me, setMe] = useState<MeResponse | null>(null);
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const [preferredGymId, setPreferredGymId] = useState<string | null>(null);

  const applyProfile = useCallback((profile: MeResponse | null) => {
    setMe(profile);
    setStatus(profile ? "authenticated" : "unauthenticated");
    if (profile) setPreferredGymId(readStoredGymId());
  }, []);

  const reload = useCallback(async () => {
    const profile = await api.auth.me();
    applyProfile(profile);
    return profile;
  }, [applyProfile]);

  // Restore the session on first load using the HttpOnly refresh cookie.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      if (!hasSessionHint()) {
        applyProfile(null); // never signed in here: skip a refresh that would fail
        return;
      }
      try {
        const tokens = await refreshSession();
        if (cancelled) return;
        if (!tokens) {
          applyProfile(null);
          return;
        }
        const profile = await api.auth.me();
        if (!cancelled) applyProfile(profile);
      } catch (error) {
        if (cancelled) return;
        setConnectionError(describeError(error));
        applyProfile(null);
      }
    })();
    const unsubscribe = onSessionEnded(() => applyProfile(null)); // expired/revoked mid-use
    return () => {
      cancelled = true;
      unsubscribe();
    };
  }, [applyProfile]);

  const login = useCallback(
    async (email: string, password: string) => {
      const tokens = await api.auth.login({ email, password });
      startSession(tokens.access_token);
      setConnectionError(null);
      await reload();
    },
    [reload],
  );

  const register = useCallback(
    async (fullName: string, email: string, password: string) => {
      const tokens = await api.auth.register({ full_name: fullName, email, password });
      startSession(tokens.access_token);
      setConnectionError(null);
      await reload();
    },
    [reload],
  );

  const logout = useCallback(async () => {
    try {
      await api.auth.logout(); // revokes the session server-side and clears the cookie
    } catch {
      // Even if the API is unreachable, forget the session locally.
    }
    endSession();
    storeGymId(null);
    applyProfile(null);
  }, [applyProfile]);

  const selectGym = useCallback((gymId: string) => {
    storeGymId(gymId);
    setPreferredGymId(gymId);
  }, []);

  const activeMembership = useMemo(() => {
    const usable = me?.memberships.filter((m) => m.status === "active" && m.gym.status === "active") ?? [];
    return usable.find((m) => m.gym.id === preferredGymId) ?? usable[0] ?? null;
  }, [me, preferredGymId]);

  const value = useMemo<AuthContextValue>(
    () => ({ status, me, connectionError, activeMembership, selectGym, login, register, logout, reload }),
    [status, me, connectionError, activeMembership, selectGym, login, register, logout, reload],
  );

  return <AuthContext value={value}>{children}</AuthContext>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside <AuthProvider>");
  return context;
}
