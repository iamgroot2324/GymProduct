import { ApiError, apiErrorFromResponse } from "./errors";
import type {
  AuditLogEntry,
  ClientType,
  Gym,
  GymUpdate,
  Invitation,
  InvitationAccepted,
  InvitationCreated,
  InvitationCreateRequest,
  InvitationPreview,
  InvitationStatus,
  LoginRequest,
  MeResponse,
  Membership,
  OnboardingRequest,
  OnboardingResponse,
  Page,
  PageParams,
  Readiness,
  RegisterRequest,
  StaffMember,
  StaffUpdateRequest,
  TokenResponse,
} from "./types";

export const API_PREFIX = "/api/v1";

/** 401 codes after which a token refresh may succeed (others mean "sign in again"). */
const REFRESHABLE_CODES = new Set(["token_expired", "invalid_token"]);

export interface ApiClientOptions {
  /** API origin, e.g. "http://localhost:8000" (no trailing /api/v1). */
  baseUrl: string;
  /** "web" uses the HttpOnly refresh cookie; "mobile" sends refresh tokens in the body. */
  clientType: ClientType;
  /** Returns the current in-memory access token, if any. */
  getAccessToken: () => string | null;
  /**
   * Called once when an authenticated request fails with an expired/invalid access token.
   * Must obtain a new access token (and store it) or return null when the session is over.
   * Implementations should de-duplicate concurrent calls (refresh tokens are single-use).
   */
  refreshAccessToken?: () => Promise<string | null>;
  fetch?: typeof fetch;
}

interface RequestOptions {
  body?: unknown;
  query?: Record<string, string | number | undefined>;
  /** Attach the bearer token (default true). */
  auth?: boolean;
  signal?: AbortSignal;
}

function buildQuery(query: RequestOptions["query"]): string {
  if (!query) return "";
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined) params.set(key, String(value));
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

const id = (value: string) => encodeURIComponent(value);

export function createApiClient(options: ApiClientOptions) {
  const fetchImpl = options.fetch ?? globalThis.fetch.bind(globalThis);
  const root = `${options.baseUrl.replace(/\/+$/, "")}${API_PREFIX}`;

  async function send(method: string, path: string, opts: RequestOptions): Promise<Response> {
    const headers: Record<string, string> = {
      Accept: "application/json",
      "X-Client-Type": options.clientType,
    };
    if (opts.body !== undefined) headers["Content-Type"] = "application/json";
    const token = opts.auth === false ? null : options.getAccessToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    try {
      return await fetchImpl(`${root}${path}${buildQuery(opts.query)}`, {
        method,
        headers,
        body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
        // Browsers must send/receive the refresh cookie; native apps never need cookies.
        credentials: options.clientType === "web" ? "include" : "omit",
        signal: opts.signal,
      });
    } catch (error) {
      // Re-throw cancellations untouched (React Native has no DOMException, so check the name).
      if (error instanceof Error && error.name === "AbortError") throw error;
      throw new ApiError(
        0,
        "network_error",
        "Could not reach the GymNexus server. Check your connection and try again.",
      );
    }
  }

  async function request<T>(method: string, path: string, opts: RequestOptions = {}): Promise<T> {
    let response = await send(method, path, opts);

    if (response.status === 401 && opts.auth !== false && options.refreshAccessToken) {
      const error = await apiErrorFromResponse(response.clone());
      if (REFRESHABLE_CODES.has(error.code) && (await options.refreshAccessToken())) {
        response = await send(method, path, opts); // retry exactly once
      }
    }
    if (!response.ok) throw await apiErrorFromResponse(response);
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  return {
    request,
    health: {
      live: () => request<{ status: "ok" }>("GET", "/health", { auth: false }),
      ready: () => request<Readiness>("GET", "/health/ready", { auth: false }),
    },
    auth: {
      register: (body: RegisterRequest) =>
        request<TokenResponse>("POST", "/auth/register", { body, auth: false }),
      login: (body: LoginRequest) =>
        request<TokenResponse>("POST", "/auth/login", { body, auth: false }),
      /** Web: omit the token (the cookie is used). Mobile: pass the stored refresh token. */
      refresh: (refreshToken?: string) =>
        request<TokenResponse>("POST", "/auth/refresh", {
          body: refreshToken ? { refresh_token: refreshToken } : undefined,
          auth: false,
        }),
      logout: () => request<void>("POST", "/auth/logout"),
      logoutAll: () => request<void>("POST", "/auth/logout-all"),
      me: () => request<MeResponse>("GET", "/auth/me"),
    },
    onboarding: {
      create: (body: OnboardingRequest) =>
        request<OnboardingResponse>("POST", "/onboarding", { body }),
    },
    gyms: {
      listMine: () => request<Membership[]>("GET", "/gyms"),
      get: (gymId: string) => request<Gym>("GET", `/gyms/${id(gymId)}`),
      update: (gymId: string, body: GymUpdate) =>
        request<Gym>("PATCH", `/gyms/${id(gymId)}`, { body }),
    },
    staff: {
      list: (gymId: string, page: PageParams = {}) =>
        request<Page<StaffMember>>("GET", `/gyms/${id(gymId)}/staff`, { query: { ...page } }),
      update: (gymId: string, membershipId: string, body: StaffUpdateRequest) =>
        request<StaffMember>("PATCH", `/gyms/${id(gymId)}/staff/${id(membershipId)}`, { body }),
      remove: (gymId: string, membershipId: string) =>
        request<void>("DELETE", `/gyms/${id(gymId)}/staff/${id(membershipId)}`),
    },
    invitations: {
      create: (gymId: string, body: InvitationCreateRequest) =>
        request<InvitationCreated>("POST", `/gyms/${id(gymId)}/invitations`, { body }),
      list: (gymId: string, params: PageParams & { status?: InvitationStatus } = {}) =>
        request<Page<Invitation>>("GET", `/gyms/${id(gymId)}/invitations`, {
          query: { ...params },
        }),
      revoke: (gymId: string, invitationId: string) =>
        request<Invitation>("POST", `/gyms/${id(gymId)}/invitations/${id(invitationId)}/revoke`),
      preview: (token: string) =>
        request<InvitationPreview>("POST", "/invitations/preview", { body: { token }, auth: false }),
      accept: (token: string) =>
        request<InvitationAccepted>("POST", "/invitations/accept", { body: { token } }),
    },
    audit: {
      list: (gymId: string, page: PageParams = {}) =>
        request<Page<AuditLogEntry>>("GET", `/gyms/${id(gymId)}/audit-logs`, {
          query: { ...page },
        }),
    },
  };
}

export type ApiClient = ReturnType<typeof createApiClient>;
