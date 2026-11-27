import { createApiClient, isApiError, type TokenResponse } from "@gymnexus/api-client";

import { API_URL } from "./config";

/*
 * Browser session handling
 * ------------------------
 * - The access token lives in memory only (never localStorage), limiting what an XSS bug
 *   could steal. A page reload restores it through the refresh cookie.
 * - The refresh token is an HttpOnly cookie set by the API and scoped to /api/v1/auth;
 *   JavaScript can never read it.
 * - Refresh tokens are single-use: presenting one twice looks like theft and revokes the
 *   session. So refreshes are single-flight within a tab and serialized across tabs with
 *   the Web Locks API (each tab then presents the newest cookie).
 */

let accessToken: string | null = null;
let inflightRefresh: Promise<TokenResponse | null> | null = null;
const sessionEndedListeners = new Set<() => void>();

// Non-secret hint that this browser probably holds a refresh cookie. It only lets anonymous
// visitors skip a refresh call that is bound to fail; the HttpOnly cookie remains the sole
// credential, and a stale hint just costs one rejected refresh.
const SESSION_HINT_KEY = "gymnexus.hasSession";

function setSessionHint(active: boolean): void {
  try {
    if (active) window.localStorage.setItem(SESSION_HINT_KEY, "1");
    else window.localStorage.removeItem(SESSION_HINT_KEY);
  } catch {
    // storage unavailable: refresh will simply always be attempted
  }
}

export function hasSessionHint(): boolean {
  try {
    return window.localStorage.getItem(SESSION_HINT_KEY) === "1";
  } catch {
    return true;
  }
}

export function getAccessToken(): string | null {
  return accessToken;
}

/** Record a newly issued access token (after login, registration or refresh). */
export function startSession(token: string): void {
  accessToken = token;
  setSessionHint(true);
}

/** Forget the session locally (after logout or when it can no longer be refreshed). */
export function endSession(): void {
  accessToken = null;
  setSessionHint(false);
}

/** Notified when an existing session can no longer be refreshed (expired or revoked). */
export function onSessionEnded(listener: () => void): () => void {
  sessionEndedListeners.add(listener);
  return () => {
    sessionEndedListeners.delete(listener);
  };
}

async function exchangeRefreshCookie(): Promise<TokenResponse | null> {
  try {
    const tokens = await api.auth.refresh();
    startSession(tokens.access_token);
    return tokens;
  } catch (error) {
    if (isApiError(error) && error.status === 401) {
      const hadSession = accessToken !== null;
      endSession();
      if (hadSession) sessionEndedListeners.forEach((listener) => listener());
      return null;
    }
    throw error; // network problems etc.: keep the hint, the session may still be valid
  }
}

/** Run `task` while holding a cross-tab lock (falls back to no lock where unsupported). */
function withCrossTabLock<T>(name: string, task: () => Promise<T>): Promise<T> {
  const locks = typeof navigator !== "undefined" && "locks" in navigator ? navigator.locks : null;
  if (!locks) return task();
  return new Promise<T>((resolve, reject) => {
    // The lock is held until the returned promise settles.
    void locks.request(name, () => task().then(resolve, reject));
  });
}

/** Obtain a fresh access token from the refresh cookie; null if there is no valid session. */
export function refreshSession(): Promise<TokenResponse | null> {
  if (!inflightRefresh) {
    const run = withCrossTabLock("gymnexus:refresh-session", exchangeRefreshCookie);
    inflightRefresh = run.finally(() => {
      inflightRefresh = null;
    });
  }
  return inflightRefresh;
}

export const api = createApiClient({
  baseUrl: API_URL,
  clientType: "web",
  getAccessToken,
  refreshAccessToken: async () => (await refreshSession())?.access_token ?? null,
});
