import { createApiClient, isApiError, type TokenResponse } from "@gymnexus/api-client";

import { API_URL } from "../config";
import { tokenStore } from "./tokenStore";

/**
 * Session plumbing shared by the whole app: the API client and token refresh.
 *
 * Refresh tokens are single-use: the server rotates them on every refresh and treats
 * reuse of an old one as theft (revoking the session). Concurrent refreshes would race
 * on the same token, so every caller shares one in-flight refresh ("single flight").
 */

export type RefreshOutcome =
  | { kind: "refreshed"; accessToken: string }
  /** No usable session: no stored token, or the server rejected it (401). */
  | { kind: "signed_out" }
  /** Network failure, rate limit or server error: keep the token and retry later. */
  | { kind: "unreachable" };

let inFlight: Promise<RefreshOutcome> | null = null;
let sessionExpiredListener: (() => void) | null = null;

/** Registers a callback fired when the server ends the session (e.g. revoked, expired). */
export function onSessionExpired(listener: (() => void) | null): void {
  sessionExpiredListener = listener;
}

export async function saveTokens(tokens: TokenResponse): Promise<void> {
  tokenStore.setAccessToken(tokens.access_token);
  if (tokens.refresh_token) {
    await tokenStore.setRefreshToken(tokens.refresh_token);
  }
}

export async function clearTokens(): Promise<void> {
  tokenStore.setAccessToken(null);
  await tokenStore.clearRefreshToken();
}

async function performRefresh(): Promise<RefreshOutcome> {
  const refreshToken = await tokenStore.getRefreshToken();
  if (!refreshToken) return { kind: "signed_out" };
  try {
    const tokens = await api.auth.refresh(refreshToken);
    await saveTokens(tokens);
    return { kind: "refreshed", accessToken: tokens.access_token };
  } catch (error) {
    if (isApiError(error) && error.status === 401) {
      // Expired, revoked, reused or disabled: this refresh token is dead.
      await clearTokens();
      sessionExpiredListener?.();
      return { kind: "signed_out" };
    }
    return { kind: "unreachable" };
  }
}

/** Refresh the session, sharing a single request between concurrent callers. */
export function refreshSession(): Promise<RefreshOutcome> {
  if (!inFlight) {
    inFlight = performRefresh().finally(() => {
      inFlight = null;
    });
  }
  return inFlight;
}

export const api = createApiClient({
  baseUrl: API_URL,
  clientType: "mobile",
  getAccessToken: () => tokenStore.getAccessToken(),
  refreshAccessToken: async () => {
    const outcome = await refreshSession();
    return outcome.kind === "refreshed" ? outcome.accessToken : null;
  },
});
