import {
  isApiError,
  type MeResponse,
  type Membership,
  type Organization,
  type RegisterRequest,
  type User,
} from "@gymnexus/api-client";
import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

import { api, clearTokens, onSessionExpired, refreshSession, saveTokens } from "./session";

/**
 * - loading: restoring a stored session on launch
 * - authenticated / unauthenticated: self-explanatory
 * - unreachable: a session may exist but the server could not be reached; the stored
 *   refresh token is kept so the user is not logged out just for being offline
 */
export type AuthStatus = "loading" | "authenticated" | "unauthenticated" | "unreachable";

interface AuthState {
  status: AuthStatus;
  profile: MeResponse | null;
}

interface AuthContextValue {
  status: AuthStatus;
  user: User | null;
  memberships: Membership[];
  organization: Organization | null;
  login: (email: string, password: string) => Promise<void>;
  register: (input: RegisterRequest) => Promise<void>;
  /** Revokes the session on the server (best effort), then forgets it on this device. */
  logout: () => Promise<void>;
  /** Re-fetches the user's profile and gym memberships. */
  reloadProfile: () => Promise<void>;
  /** Retries restoring the stored session (used from the "unreachable" state). */
  restoreSession: () => Promise<void>;
  /** Forgets the session on this device without contacting the server. */
  signOutLocally: () => Promise<void>;
}

const SIGNED_OUT: AuthState = { status: "unauthenticated", profile: null };
const UNREACHABLE: AuthState = { status: "unreachable", profile: null };

/** Works out the auth state from the refresh token stored on the device. */
async function resolveStoredSession(): Promise<AuthState> {
  try {
    const outcome = await refreshSession();
    if (outcome.kind === "signed_out") return SIGNED_OUT;
    if (outcome.kind === "unreachable") return UNREACHABLE;
    return { status: "authenticated", profile: await api.auth.me() };
  } catch (error) {
    // Network failure (status 0), rate limit or server error: keep the session for later.
    if (isApiError(error) && error.status !== 401) return UNREACHABLE;
    // 401, or the secure store could not be read: start from a clean, signed-out state.
    await clearTokens().catch(() => undefined);
    return SIGNED_OUT;
  }
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({ status: "loading", profile: null });

  const markSignedOut = useCallback(() => setState(SIGNED_OUT), []);

  useEffect(() => {
    let active = true;
    // If the server ends the session while the app is in use (refresh rejected),
    // drop back to the sign-in screens.
    onSessionExpired(markSignedOut);
    void resolveStoredSession().then((next) => {
      if (active) setState(next);
    });
    return () => {
      active = false;
      onSessionExpired(null);
    };
  }, [markSignedOut]);

  const signOutLocally = useCallback(async () => {
    await clearTokens();
    setState(SIGNED_OUT);
  }, []);

  const restoreSession = useCallback(async () => {
    setState((current) => ({ ...current, status: "loading" }));
    setState(await resolveStoredSession());
  }, []);

  const loadProfile = useCallback(async () => {
    const profile = await api.auth.me();
    setState({ status: "authenticated", profile });
  }, []);

  const login = useCallback(
    async (email: string, password: string) => {
      const tokens = await api.auth.login({ email, password });
      await saveTokens(tokens);
      await loadProfile();
    },
    [loadProfile],
  );

  const register = useCallback(
    async (input: RegisterRequest) => {
      const tokens = await api.auth.register(input);
      await saveTokens(tokens);
      await loadProfile();
    },
    [loadProfile],
  );

  const logout = useCallback(async () => {
    try {
      await api.auth.logout();
    } catch {
      // Offline or already revoked: forgetting the tokens locally still signs this device out.
    }
    await signOutLocally();
  }, [signOutLocally]);

  const reloadProfile = useCallback(async () => {
    try {
      await loadProfile();
    } catch (error) {
      if (isApiError(error) && error.status === 401) {
        await signOutLocally();
        return;
      }
      throw error;
    }
  }, [loadProfile, signOutLocally]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status: state.status,
      user: state.profile?.user ?? null,
      memberships: state.profile?.memberships ?? [],
      organization: state.profile?.organization ?? null,
      login,
      register,
      logout,
      reloadProfile,
      restoreSession,
      signOutLocally,
    }),
    [state, login, register, logout, reloadProfile, restoreSession, signOutLocally],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside <AuthProvider>.");
  return context;
}
