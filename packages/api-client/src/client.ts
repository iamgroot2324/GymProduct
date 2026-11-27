import type {
  AttendanceAnalytics,
  AttendanceCorrection,
  AttendanceDetail,
  AttendanceExportParams,
  AttendanceListParams,
  AttendanceRecord,
  CheckInResult,
  Eligibility,
  MemberAppAccess,
  MemberAppInvite,
  MemberAttendanceSummary,
  QrCredential,
  TodayOverview,
} from "./attendance-types";
import { ApiError, apiErrorFromResponse } from "./errors";
import type {
  GymMember,
  MemberCreate,
  MemberListParams,
  MemberStats,
  MemberStatus,
  MemberUpdate,
  MembershipPlan,
  PlanCreate,
  PlanListParams,
  PlanQuote,
  PlanTemplate,
  PlanUpdate,
  Subscription,
  SubscriptionCreate,
  SubscriptionListParams,
  SubscriptionRenew,
} from "./membership-types";
import type {
  AppNotification,
  BillingSettings,
  BillingSettingsUpdate,
  DateRange,
  FinanceSummary,
  GatewayStatus,
  Invoice,
  InvoiceListParams,
  InvoiceUpdate,
  NotificationListParams,
  NotificationPreference,
  OnlineCheckout,
  OnlinePaymentCreate,
  Payment,
  PaymentCreate,
  PaymentDetail,
  PaymentListParams,
  RefundCreate,
  ReminderRunResult,
  RevenuePoint,
  VerifyResult,
} from "./finance-types";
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

/** React Native's FormData accepts this shape for local files. */
export interface NativeFile {
  uri: string;
  name: string;
  type: string;
}

interface RequestOptions {
  /** A JSON-serializable value, or FormData for file uploads. */
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined>;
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
    const isForm = typeof FormData !== "undefined" && opts.body instanceof FormData;
    // For FormData the runtime sets the multipart Content-Type (with boundary) itself.
    if (opts.body !== undefined && !isForm) headers["Content-Type"] = "application/json";
    const token = opts.auth === false ? null : options.getAccessToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    try {
      return await fetchImpl(`${root}${path}${buildQuery(opts.query)}`, {
        method,
        headers,
        body:
          opts.body === undefined
            ? undefined
            : isForm
              ? (opts.body as FormData)
              : JSON.stringify(opts.body),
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

  async function sendChecked(method: string, path: string, opts: RequestOptions): Promise<Response> {
    let response = await send(method, path, opts);

    if (response.status === 401 && opts.auth !== false && options.refreshAccessToken) {
      const error = await apiErrorFromResponse(response.clone());
      if (REFRESHABLE_CODES.has(error.code) && (await options.refreshAccessToken())) {
        response = await send(method, path, opts); // retry exactly once
      }
    }
    if (!response.ok) throw await apiErrorFromResponse(response);
    return response;
  }

  async function request<T>(method: string, path: string, opts: RequestOptions = {}): Promise<T> {
    const response = await sendChecked(method, path, opts);
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  /** Authenticated binary download (member photo, PDF, CSV). */
  async function requestBlob(path: string, query?: RequestOptions["query"]): Promise<Blob> {
    return (await sendChecked("GET", path, { query })).blob();
  }

  const gym = (gymId: string) => `/gyms/${id(gymId)}`;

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
    members: {
      stats: (gymId: string) => request<MemberStats>("GET", `${gym(gymId)}/members/stats`),
      list: (gymId: string, params: MemberListParams = {}) =>
        request<Page<GymMember>>("GET", `${gym(gymId)}/members`, { query: { ...params } }),
      get: (gymId: string, memberId: string) =>
        request<GymMember>("GET", `${gym(gymId)}/members/${id(memberId)}`),
      create: (gymId: string, body: MemberCreate) =>
        request<GymMember>("POST", `${gym(gymId)}/members`, { body }),
      update: (gymId: string, memberId: string, body: MemberUpdate) =>
        request<GymMember>("PATCH", `${gym(gymId)}/members/${id(memberId)}`, { body }),
      setStatus: (gymId: string, memberId: string, status: MemberStatus, reason?: string) =>
        request<GymMember>("POST", `${gym(gymId)}/members/${id(memberId)}/status`, {
          body: { status, reason: reason?.trim() ? reason.trim() : null },
        }),
      /** Web: pass a File/Blob. React Native: pass `{ uri, name, type }`. JPEG/PNG/WebP, max 2 MB. */
      uploadPhoto: (gymId: string, memberId: string, file: Blob | NativeFile, filename = "photo") => {
        const form = new FormData();
        form.append("file", file as Blob, filename);
        return request<GymMember>("PUT", `${gym(gymId)}/members/${id(memberId)}/photo`, { body: form });
      },
      photo: (gymId: string, memberId: string) =>
        requestBlob(`${gym(gymId)}/members/${id(memberId)}/photo`),
      removePhoto: (gymId: string, memberId: string) =>
        request<void>("DELETE", `${gym(gymId)}/members/${id(memberId)}/photo`),
      subscriptions: (gymId: string, memberId: string) =>
        request<Subscription[]>("GET", `${gym(gymId)}/members/${id(memberId)}/subscriptions`),
      assignPlan: (gymId: string, memberId: string, body: SubscriptionCreate) =>
        request<Subscription>("POST", `${gym(gymId)}/members/${id(memberId)}/subscriptions`, { body }),
    },
    plans: {
      templates: (gymId: string) => request<PlanTemplate[]>("GET", `${gym(gymId)}/plans/templates`),
      list: (gymId: string, params: PlanListParams = {}) =>
        request<Page<MembershipPlan>>("GET", `${gym(gymId)}/plans`, { query: { ...params } }),
      get: (gymId: string, planId: string) =>
        request<MembershipPlan>("GET", `${gym(gymId)}/plans/${id(planId)}`),
      create: (gymId: string, body: PlanCreate) =>
        request<MembershipPlan>("POST", `${gym(gymId)}/plans`, { body }),
      update: (gymId: string, planId: string, body: PlanUpdate) =>
        request<MembershipPlan>("PATCH", `${gym(gymId)}/plans/${id(planId)}`, { body }),
      setActive: (gymId: string, planId: string, active: boolean) =>
        request<MembershipPlan>(
          "POST",
          `${gym(gymId)}/plans/${id(planId)}/${active ? "activate" : "deactivate"}`,
        ),
      /** Server-calculated expiry date and amount for a start date and discount. */
      quote: (gymId: string, planId: string, params: { start_date?: string; discount_amount?: string } = {}) =>
        request<PlanQuote>("GET", `${gym(gymId)}/plans/${id(planId)}/quote`, { query: { ...params } }),
    },
    subscriptions: {
      list: (gymId: string, params: SubscriptionListParams = {}) =>
        request<Page<Subscription>>("GET", `${gym(gymId)}/subscriptions`, { query: { ...params } }),
      get: (gymId: string, subscriptionId: string) =>
        request<Subscription>("GET", `${gym(gymId)}/subscriptions/${id(subscriptionId)}`),
      renew: (gymId: string, subscriptionId: string, body: SubscriptionRenew = {}) =>
        request<Subscription>("POST", `${gym(gymId)}/subscriptions/${id(subscriptionId)}/renew`, { body }),
      cancel: (gymId: string, subscriptionId: string, reason: string) =>
        request<Subscription>("POST", `${gym(gymId)}/subscriptions/${id(subscriptionId)}/cancel`, {
          body: { reason },
        }),
    },
    invoices: {
      list: (gymId: string, params: InvoiceListParams = {}) =>
        request<Page<Invoice>>("GET", `${gym(gymId)}/invoices`, { query: { ...params } }),
      /** Includes line items. */
      get: (gymId: string, invoiceId: string) =>
        request<Invoice>("GET", `${gym(gymId)}/invoices/${id(invoiceId)}`),
      update: (gymId: string, invoiceId: string, body: InvoiceUpdate) =>
        request<Invoice>("PATCH", `${gym(gymId)}/invoices/${id(invoiceId)}`, { body }),
      cancel: (gymId: string, invoiceId: string, reason: string) =>
        request<Invoice>("POST", `${gym(gymId)}/invoices/${id(invoiceId)}/cancel`, { body: { reason } }),
      /** For subscriptions sold before invoicing existed. */
      createForSubscription: (gymId: string, subscriptionId: string) =>
        request<Invoice>("POST", `${gym(gymId)}/invoices/from-subscription/${id(subscriptionId)}`),
      payments: (gymId: string, invoiceId: string) =>
        request<Payment[]>("GET", `${gym(gymId)}/invoices/${id(invoiceId)}/payments`),
      /** Cash / bank transfer / other. Safe to retry with the same idempotency_key. */
      recordPayment: (gymId: string, invoiceId: string, body: PaymentCreate) =>
        request<Payment>("POST", `${gym(gymId)}/invoices/${id(invoiceId)}/payments`, { body }),
      /** Starts an eSewa/Khalti checkout. The payment stays pending until the server verifies it. */
      startOnlinePayment: (gymId: string, invoiceId: string, body: OnlinePaymentCreate) =>
        request<OnlineCheckout>("POST", `${gym(gymId)}/invoices/${id(invoiceId)}/online-payments`, { body }),
      pdf: (gymId: string, invoiceId: string) =>
        requestBlob(`${gym(gymId)}/invoices/${id(invoiceId)}/pdf`),
    },
    payments: {
      list: (gymId: string, params: PaymentListParams = {}) =>
        request<Page<Payment>>("GET", `${gym(gymId)}/payments`, { query: { ...params } }),
      get: (gymId: string, paymentId: string) =>
        request<PaymentDetail>("GET", `${gym(gymId)}/payments/${id(paymentId)}`),
      approve: (gymId: string, paymentId: string) =>
        request<PaymentDetail>("POST", `${gym(gymId)}/payments/${id(paymentId)}/approve`),
      reject: (gymId: string, paymentId: string, reason: string) =>
        request<PaymentDetail>("POST", `${gym(gymId)}/payments/${id(paymentId)}/reject`, { body: { reason } }),
      cancel: (gymId: string, paymentId: string, reason: string) =>
        request<PaymentDetail>("POST", `${gym(gymId)}/payments/${id(paymentId)}/cancel`, { body: { reason } }),
      refund: (gymId: string, paymentId: string, body: RefundCreate) =>
        request<PaymentDetail>("POST", `${gym(gymId)}/payments/${id(paymentId)}/refunds`, { body }),
      /** Ask the provider again (online payments). */
      verify: (gymId: string, paymentId: string) =>
        request<VerifyResult>("POST", `${gym(gymId)}/payments/${id(paymentId)}/verify`),
      /** Bank-transfer proof. Web: File/Blob. React Native: `{ uri, name, type }`. PDF/JPEG/PNG/WebP, max 5 MB. */
      uploadProof: (gymId: string, paymentId: string, file: Blob | NativeFile, filename = "proof") => {
        const form = new FormData();
        form.append("file", file as Blob, filename);
        return request<PaymentDetail>("PUT", `${gym(gymId)}/payments/${id(paymentId)}/proof`, { body: form });
      },
      proof: (gymId: string, paymentId: string) =>
        requestBlob(`${gym(gymId)}/payments/${id(paymentId)}/proof`),
      receiptPdf: (gymId: string, paymentId: string) =>
        requestBlob(`${gym(gymId)}/payments/${id(paymentId)}/receipt.pdf`),
    },
    finance: {
      settings: (gymId: string) => request<BillingSettings>("GET", `${gym(gymId)}/finance/settings`),
      updateSettings: (gymId: string, body: BillingSettingsUpdate) =>
        request<BillingSettings>("PATCH", `${gym(gymId)}/finance/settings`, { body }),
      gateways: (gymId: string) => request<GatewayStatus[]>("GET", `${gym(gymId)}/finance/gateways`),
      summary: (gymId: string, range: DateRange = {}) =>
        request<FinanceSummary>("GET", `${gym(gymId)}/finance/summary`, { query: { ...range } }),
      revenue: (gymId: string, params: DateRange & { granularity?: "day" | "month" } = {}) =>
        request<RevenuePoint[]>("GET", `${gym(gymId)}/finance/revenue`, { query: { ...params } }),
      exportCsv: (gymId: string, range: DateRange = {}) =>
        requestBlob(`${gym(gymId)}/finance/export.csv`, { ...range }),
    },
    notifications: {
      list: (gymId: string, params: NotificationListParams = {}) =>
        request<Page<AppNotification>>("GET", `${gym(gymId)}/notifications`, { query: { ...params } }),
      markRead: (gymId: string, notificationId: string) =>
        request<AppNotification>("POST", `${gym(gymId)}/notifications/${id(notificationId)}/read`),
      runReminders: (gymId: string) => request<ReminderRunResult>("POST", `${gym(gymId)}/reminders/run`),
      preferences: (gymId: string, memberId: string) =>
        request<NotificationPreference>("GET", `${gym(gymId)}/members/${id(memberId)}/notification-preferences`),
      setPreferences: (gymId: string, memberId: string, emailReminders: boolean) =>
        request<NotificationPreference>("PUT", `${gym(gymId)}/members/${id(memberId)}/notification-preferences`, {
          body: { email_reminders: emailReminders },
        }),
    },
    attendance: {
      /** Validate and consume a member's QR code (server decides eligibility). */
      scan: (gymId: string, payload: string) =>
        request<CheckInResult>("POST", `${gym(gymId)}/attendance/scan`, { body: { payload } }),
      manualCheckIn: (gymId: string, memberId: string, reason: string) =>
        request<CheckInResult>("POST", `${gym(gymId)}/attendance/check-in`, {
          body: { member_id: memberId, reason },
        }),
      checkOut: (gymId: string, recordId: string, note?: string) =>
        request<AttendanceRecord>("POST", `${gym(gymId)}/attendance/${id(recordId)}/check-out`, {
          body: { note: note?.trim() ? note.trim() : null },
        }),
      checkOutMember: (gymId: string, memberId: string, note?: string) =>
        request<AttendanceRecord>("POST", `${gym(gymId)}/attendance/check-out`, {
          body: { member_id: memberId, note: note?.trim() ? note.trim() : null },
        }),
      current: (gymId: string) => request<AttendanceRecord[]>("GET", `${gym(gymId)}/attendance/current`),
      today: (gymId: string) => request<TodayOverview>("GET", `${gym(gymId)}/attendance/today`),
      list: (gymId: string, params: AttendanceListParams = {}) =>
        request<Page<AttendanceRecord>>("GET", `${gym(gymId)}/attendance`, { query: { ...params } }),
      get: (gymId: string, recordId: string) =>
        request<AttendanceDetail>("GET", `${gym(gymId)}/attendance/${id(recordId)}`),
      correct: (gymId: string, recordId: string, body: AttendanceCorrection) =>
        request<AttendanceRecord>("PATCH", `${gym(gymId)}/attendance/${id(recordId)}`, { body }),
      void: (gymId: string, recordId: string, reason: string) =>
        request<AttendanceRecord>("POST", `${gym(gymId)}/attendance/${id(recordId)}/void`, {
          body: { reason },
        }),
      exportCsv: (gymId: string, params: AttendanceExportParams = {}) =>
        requestBlob(`${gym(gymId)}/attendance/export.csv`, { ...params }),
      analytics: (gymId: string, range: { date_from?: string; date_to?: string } = {}) =>
        request<AttendanceAnalytics>("GET", `${gym(gymId)}/attendance/analytics`, { query: { ...range } }),
      memberSummary: (gymId: string, memberId: string) =>
        request<MemberAttendanceSummary>("GET", `${gym(gymId)}/members/${id(memberId)}/attendance/summary`),
      memberEligibility: (gymId: string, memberId: string) =>
        request<Eligibility>("GET", `${gym(gymId)}/members/${id(memberId)}/eligibility`),
    },
    memberApp: {
      access: (gymId: string, memberId: string) =>
        request<MemberAppAccess>("GET", `${gym(gymId)}/members/${id(memberId)}/app-access`),
      invite: (gymId: string, memberId: string) =>
        request<MemberAppInvite>("POST", `${gym(gymId)}/members/${id(memberId)}/app-access`),
      revoke: (gymId: string, memberId: string) =>
        request<void>("DELETE", `${gym(gymId)}/members/${id(memberId)}/app-access`),
    },
    /** For member-app logins (role "member"). */
    me: {
      attendanceQr: (gymId: string) => request<QrCredential>("POST", `${gym(gymId)}/me/attendance-qr`),
      eligibility: (gymId: string) => request<Eligibility>("GET", `${gym(gymId)}/me/eligibility`),
      attendance: (gymId: string, page: PageParams = {}) =>
        request<Page<AttendanceRecord>>("GET", `${gym(gymId)}/me/attendance`, { query: { ...page } }),
      attendanceSummary: (gymId: string) =>
        request<MemberAttendanceSummary>("GET", `${gym(gymId)}/me/attendance/summary`),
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
