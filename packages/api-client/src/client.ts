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
import type {
  AiConsent,
  AiConsentInput,
  AiConversation,
  AiConversationDetail,
  AiFeature,
  AiMessage,
  AiMyUsage,
  AiSettings,
  AiSettingsInput,
  AiStatus,
  BusinessOverview,
  ExerciseAlternatives,
  KnowledgeDocument,
  KnowledgeSearchResult,
  KnowledgeUpload,
  NutritionProfile,
  PlanDraftSuggestion,
  PlanSuggestionInput,
  ProgressPrediction,
  RecommendationInput,
  TrainerMemberSummary,
  TrainerRoster,
  TrainingRestrictions,
  WorkoutRecommendation,
} from "./ai-types";
import { ApiError, apiErrorFromResponse } from "./errors";
import type { EmailConsent, InboxNotification } from "./inbox-types";
import type {
  AvailableSlots,
  BookableTrainer,
  MySession,
  SessionBookInput,
  SessionListParams,
  SessionRescheduleInput,
  SlotParams,
  TrainingSession,
  TrainingSessionDetail,
} from "./training-session-types";
import type {
  ExerciseHistoryPoint,
  SetRecordInput,
  WorkoutHistoryParams,
  WorkoutProgress,
  WorkoutSession,
  WorkoutSummary,
} from "./workout-tracking-types";
import type {
  AssignmentCreate,
  AssignmentListParams,
  MyAssignment,
  MyAssignmentDetail,
  WorkoutAssignment,
  WorkoutAssignmentDetail,
} from "./workout-assignment-types";
import type {
  PlanContentInput,
  PlanDayInput,
  PlanItemInput,
  PlanVersion,
  PlanVersionSummary,
  WorkoutPlan,
  WorkoutPlanDetail,
  WorkoutPlanListParams,
} from "./workout-plan-types";
import type {
  Exercise,
  ExerciseCreate,
  ExerciseFacets,
  ExerciseFilters,
  ExerciseListParams,
  ExerciseUpdate,
} from "./exercise-types";
import type {
  Availability,
  AvailabilitySlot,
  EmploymentStatus,
  TimeOff,
  TimeOffCreate,
  Trainer,
  TrainerCreate,
  TrainerDashboard,
  TrainerInvite,
  TrainerListParams,
  TrainerMemberLink,
  TrainerStatusEvent,
  TrainerUpdate,
} from "./trainer-types";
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
    exercises: {
      list: (gymId: string, params: ExerciseListParams = {}) =>
        request<Page<Exercise>>("GET", `${gym(gymId)}/exercises`, { query: { ...params } }),
      facets: (gymId: string, filters: Omit<ExerciseFilters, "category"> = {}) =>
        request<ExerciseFacets>("GET", `${gym(gymId)}/exercises/facets`, { query: { ...filters } }),
      get: (gymId: string, exerciseId: string) =>
        request<Exercise>("GET", `${gym(gymId)}/exercises/${id(exerciseId)}`),
      create: (gymId: string, body: ExerciseCreate) =>
        request<Exercise>("POST", `${gym(gymId)}/exercises`, { body }),
      update: (gymId: string, exerciseId: string, body: ExerciseUpdate) =>
        request<Exercise>("PATCH", `${gym(gymId)}/exercises/${id(exerciseId)}`, { body }),
      archive: (gymId: string, exerciseId: string) =>
        request<Exercise>("POST", `${gym(gymId)}/exercises/${id(exerciseId)}/archive`),
      restore: (gymId: string, exerciseId: string) =>
        request<Exercise>("POST", `${gym(gymId)}/exercises/${id(exerciseId)}/restore`),
    },
    workoutPlans: {
      list: (gymId: string, params: WorkoutPlanListParams = {}) =>
        request<Page<WorkoutPlan>>("GET", `${gym(gymId)}/workout-plans`, { query: { ...params } }),
      get: (gymId: string, planId: string) =>
        request<WorkoutPlanDetail>("GET", `${gym(gymId)}/workout-plans/${id(planId)}`),
      create: (gymId: string, body: PlanContentInput) =>
        request<WorkoutPlanDetail>("POST", `${gym(gymId)}/workout-plans`, { body }),
      saveDraft: (gymId: string, planId: string, revision: number, content: PlanContentInput) =>
        request<WorkoutPlanDetail>("PUT", `${gym(gymId)}/workout-plans/${id(planId)}/draft`, {
          body: { revision, content },
        }),
      addDay: (gymId: string, planId: string, revision: number, day: PlanDayInput, position?: number) =>
        request<WorkoutPlanDetail>("POST", `${gym(gymId)}/workout-plans/${id(planId)}/draft/days`, {
          body: { revision, day, position },
        }),
      removeDay: (gymId: string, planId: string, revision: number, dayKey: string) =>
        request<WorkoutPlanDetail>("DELETE", `${gym(gymId)}/workout-plans/${id(planId)}/draft/days/${id(dayKey)}`, {
          query: { revision },
        }),
      reorderDays: (gymId: string, planId: string, revision: number, dayKeys: string[]) =>
        request<WorkoutPlanDetail>("PUT", `${gym(gymId)}/workout-plans/${id(planId)}/draft/days/order`, {
          body: { revision, day_keys: dayKeys },
        }),
      addExercise: (gymId: string, planId: string, revision: number, dayKey: string, item: PlanItemInput, position?: number) =>
        request<WorkoutPlanDetail>("POST", `${gym(gymId)}/workout-plans/${id(planId)}/draft/days/${id(dayKey)}/exercises`, {
          body: { revision, item, position },
        }),
      updateExercise: (gymId: string, planId: string, revision: number, itemKey: string, item: PlanItemInput) =>
        request<WorkoutPlanDetail>("PATCH", `${gym(gymId)}/workout-plans/${id(planId)}/draft/exercises/${id(itemKey)}`, {
          body: { revision, item },
        }),
      removeExercise: (gymId: string, planId: string, revision: number, itemKey: string) =>
        request<WorkoutPlanDetail>("DELETE", `${gym(gymId)}/workout-plans/${id(planId)}/draft/exercises/${id(itemKey)}`, {
          query: { revision },
        }),
      moveExercise: (gymId: string, planId: string, revision: number, itemKey: string, toDayKey: string, position?: number) =>
        request<WorkoutPlanDetail>("POST", `${gym(gymId)}/workout-plans/${id(planId)}/draft/exercises/${id(itemKey)}/move`, {
          body: { revision, to_day_key: toDayKey, position },
        }),
      publish: (gymId: string, planId: string, revision: number) =>
        request<WorkoutPlanDetail>("POST", `${gym(gymId)}/workout-plans/${id(planId)}/publish`, { body: { revision } }),
      newVersion: (gymId: string, planId: string, revision: number) =>
        request<WorkoutPlanDetail>("POST", `${gym(gymId)}/workout-plans/${id(planId)}/new-version`, { body: { revision } }),
      discardDraft: (gymId: string, planId: string, revision: number) =>
        request<WorkoutPlanDetail>("DELETE", `${gym(gymId)}/workout-plans/${id(planId)}/draft`, { query: { revision } }),
      versions: (gymId: string, planId: string) =>
        request<PlanVersionSummary[]>("GET", `${gym(gymId)}/workout-plans/${id(planId)}/versions`),
      version: (gymId: string, planId: string, version: number) =>
        request<PlanVersion>("GET", `${gym(gymId)}/workout-plans/${id(planId)}/versions/${version}`),
      duplicate: (gymId: string, planId: string, name?: string) =>
        request<WorkoutPlanDetail>("POST", `${gym(gymId)}/workout-plans/${id(planId)}/duplicate`, {
          body: { name: name?.trim() ? name.trim() : null },
        }),
      archive: (gymId: string, planId: string) =>
        request<WorkoutPlanDetail>("POST", `${gym(gymId)}/workout-plans/${id(planId)}/archive`),
      restore: (gymId: string, planId: string) =>
        request<WorkoutPlanDetail>("POST", `${gym(gymId)}/workout-plans/${id(planId)}/restore`),
    },
    workoutAssignments: {
      list: (gymId: string, params: AssignmentListParams = {}) =>
        request<Page<WorkoutAssignment>>("GET", `${gym(gymId)}/workout-assignments`, { query: { ...params } }),
      get: (gymId: string, assignmentId: string) =>
        request<WorkoutAssignmentDetail>("GET", `${gym(gymId)}/workout-assignments/${id(assignmentId)}`),
      create: (gymId: string, body: AssignmentCreate) =>
        request<WorkoutAssignmentDetail>("POST", `${gym(gymId)}/workout-assignments`, { body }),
      pause: (gymId: string, assignmentId: string, reason: string) =>
        request<WorkoutAssignmentDetail>("POST", `${gym(gymId)}/workout-assignments/${id(assignmentId)}/pause`, {
          body: { reason },
        }),
      resume: (gymId: string, assignmentId: string, reason?: string) =>
        request<WorkoutAssignmentDetail>("POST", `${gym(gymId)}/workout-assignments/${id(assignmentId)}/resume`, {
          body: { reason: reason?.trim() ? reason.trim() : null },
        }),
      end: (gymId: string, assignmentId: string, reason: string) =>
        request<WorkoutAssignmentDetail>("POST", `${gym(gymId)}/workout-assignments/${id(assignmentId)}/end`, {
          body: { reason },
        }),
      /** Member-app logins: their own assignments. */
      mine: (gymId: string, page: PageParams = {}) =>
        request<Page<MyAssignment>>("GET", `${gym(gymId)}/me/workout-assignments`, { query: { ...page } }),
      myDetail: (gymId: string, assignmentId: string) =>
        request<MyAssignmentDetail>("GET", `${gym(gymId)}/me/workout-assignments/${id(assignmentId)}`),
    },
    workouts: {
      /** Member-app logins: their own workouts. */
      start: (gymId: string, assignmentId: string, dayNumber: number) =>
        request<WorkoutSession>("POST", `${gym(gymId)}/me/workouts`, {
          body: { assignment_id: assignmentId, day_number: dayNumber },
        }),
      /** The workout in progress, or undefined (204) when there is none. */
      current: (gymId: string) => request<WorkoutSession | undefined>("GET", `${gym(gymId)}/me/workouts/current`),
      history: (gymId: string, params: WorkoutHistoryParams = {}) =>
        request<Page<WorkoutSummary>>("GET", `${gym(gymId)}/me/workouts`, { query: { ...params } }),
      get: (gymId: string, workoutId: string) =>
        request<WorkoutSession>("GET", `${gym(gymId)}/me/workouts/${id(workoutId)}`),
      recordSet: (gymId: string, workoutId: string, exerciseLogId: string, setNumber: number, body: SetRecordInput) =>
        request<WorkoutSession>(
          "PUT",
          `${gym(gymId)}/me/workouts/${id(workoutId)}/exercises/${id(exerciseLogId)}/sets/${setNumber}`,
          { body },
        ),
      completeExercise: (gymId: string, workoutId: string, exerciseLogId: string) =>
        request<WorkoutSession>("POST", `${gym(gymId)}/me/workouts/${id(workoutId)}/exercises/${id(exerciseLogId)}/complete`),
      skipExercise: (gymId: string, workoutId: string, exerciseLogId: string, reason?: string) =>
        request<WorkoutSession>("POST", `${gym(gymId)}/me/workouts/${id(workoutId)}/exercises/${id(exerciseLogId)}/skip`, {
          body: { reason: reason?.trim() ? reason.trim() : null },
        }),
      complete: (gymId: string, workoutId: string, notes?: string) =>
        request<WorkoutSession>("POST", `${gym(gymId)}/me/workouts/${id(workoutId)}/complete`, {
          body: { notes: notes?.trim() ? notes.trim() : null },
        }),
      abandon: (gymId: string, workoutId: string) =>
        request<WorkoutSession>("POST", `${gym(gymId)}/me/workouts/${id(workoutId)}/abandon`),
      progress: (gymId: string) => request<WorkoutProgress>("GET", `${gym(gymId)}/me/progress`),
      exerciseHistory: (gymId: string, exerciseId: string) =>
        request<ExerciseHistoryPoint[]>("GET", `${gym(gymId)}/me/progress/exercises/${id(exerciseId)}`),
      /** Staff: a member's records (trainers: linked members only). */
      memberHistory: (gymId: string, memberId: string, params: WorkoutHistoryParams = {}) =>
        request<Page<WorkoutSummary>>("GET", `${gym(gymId)}/members/${id(memberId)}/workouts`, { query: { ...params } }),
      memberWorkout: (gymId: string, memberId: string, workoutId: string) =>
        request<WorkoutSession>("GET", `${gym(gymId)}/members/${id(memberId)}/workouts/${id(workoutId)}`),
      memberProgress: (gymId: string, memberId: string) =>
        request<WorkoutProgress>("GET", `${gym(gymId)}/members/${id(memberId)}/progress`),
    },
    trainingSessions: {
      list: (gymId: string, params: SessionListParams = {}) =>
        request<Page<TrainingSession>>("GET", `${gym(gymId)}/training-sessions`, { query: { ...params } }),
      get: (gymId: string, sessionId: string) =>
        request<TrainingSessionDetail>("GET", `${gym(gymId)}/training-sessions/${id(sessionId)}`),
      book: (gymId: string, body: SessionBookInput) =>
        request<TrainingSessionDetail>("POST", `${gym(gymId)}/training-sessions`, { body }),
      confirm: (gymId: string, sessionId: string) =>
        request<TrainingSessionDetail>("POST", `${gym(gymId)}/training-sessions/${id(sessionId)}/confirm`),
      cancel: (gymId: string, sessionId: string, reason: string) =>
        request<TrainingSessionDetail>("POST", `${gym(gymId)}/training-sessions/${id(sessionId)}/cancel`, {
          body: { reason },
        }),
      reschedule: (gymId: string, sessionId: string, body: SessionRescheduleInput) =>
        request<TrainingSessionDetail>("POST", `${gym(gymId)}/training-sessions/${id(sessionId)}/reschedule`, { body }),
      complete: (gymId: string, sessionId: string, notes?: string) =>
        request<TrainingSessionDetail>("POST", `${gym(gymId)}/training-sessions/${id(sessionId)}/complete`, {
          body: { notes: notes?.trim() ? notes.trim() : null },
        }),
      noShow: (gymId: string, sessionId: string, notes?: string) =>
        request<TrainingSessionDetail>("POST", `${gym(gymId)}/training-sessions/${id(sessionId)}/no-show`, {
          body: { notes: notes?.trim() ? notes.trim() : null },
        }),
      slots: (gymId: string, params: SlotParams) =>
        request<AvailableSlots>("GET", `${gym(gymId)}/training-sessions-slots`, { query: { ...params } }),
      /** Member-app logins. */
      bookableTrainers: (gymId: string) => request<BookableTrainer[]>("GET", `${gym(gymId)}/me/bookable-trainers`),
      mine: (gymId: string, params: PageParams & { when?: "upcoming" | "past" | "all" } = {}) =>
        request<Page<MySession>>("GET", `${gym(gymId)}/me/training-sessions`, { query: { ...params } }),
      myBook: (gymId: string, body: { trainer_id: string; starts_at: string; duration_minutes?: number; notes?: string | null }) =>
        request<MySession>("POST", `${gym(gymId)}/me/training-sessions`, { body }),
      myCancel: (gymId: string, sessionId: string, reason: string) =>
        request<MySession>("POST", `${gym(gymId)}/me/training-sessions/${id(sessionId)}/cancel`, { body: { reason } }),
      myReschedule: (gymId: string, sessionId: string, body: { starts_at: string; duration_minutes?: number; reason?: string | null }) =>
        request<MySession>("POST", `${gym(gymId)}/me/training-sessions/${id(sessionId)}/reschedule`, { body }),
    },
    inbox: {
      list: (gymId: string, params: PageParams & { unread?: boolean } = {}) =>
        request<Page<InboxNotification>>("GET", `${gym(gymId)}/me/notifications`, { query: { ...params } }),
      unreadCount: (gymId: string) =>
        request<{ unread: number }>("GET", `${gym(gymId)}/me/notifications/unread-count`),
      markRead: (gymId: string, notificationId: string) =>
        request<InboxNotification>("POST", `${gym(gymId)}/me/notifications/${id(notificationId)}/read`),
      markAllRead: (gymId: string) => request<void>("POST", `${gym(gymId)}/me/notifications/read-all`),
      /** Members: their own consent to reminder emails (in-app notifications are always on). */
      emailConsent: (gymId: string) => request<EmailConsent>("GET", `${gym(gymId)}/me/notification-preferences`),
      setEmailConsent: (gymId: string, emailReminders: boolean) =>
        request<EmailConsent>("PUT", `${gym(gymId)}/me/notification-preferences`, {
          body: { email_reminders: emailReminders },
        }),
    },
    trainers: {
      list: (gymId: string, params: TrainerListParams = {}) =>
        request<Page<Trainer>>("GET", `${gym(gymId)}/trainers`, { query: { ...params } }),
      get: (gymId: string, trainerId: string) =>
        request<Trainer>("GET", `${gym(gymId)}/trainers/${id(trainerId)}`),
      create: (gymId: string, body: TrainerCreate) =>
        request<Trainer>("POST", `${gym(gymId)}/trainers`, { body }),
      update: (gymId: string, trainerId: string, body: TrainerUpdate) =>
        request<Trainer>("PATCH", `${gym(gymId)}/trainers/${id(trainerId)}`, { body }),
      changeStatus: (gymId: string, trainerId: string, status: EmploymentStatus, reason?: string) =>
        request<Trainer>("POST", `${gym(gymId)}/trainers/${id(trainerId)}/status`, {
          body: { status, reason: reason?.trim() ? reason.trim() : null },
        }),
      statusHistory: (gymId: string, trainerId: string) =>
        request<TrainerStatusEvent[]>("GET", `${gym(gymId)}/trainers/${id(trainerId)}/status-history`),
      invite: (gymId: string, trainerId: string) =>
        request<TrainerInvite>("POST", `${gym(gymId)}/trainers/${id(trainerId)}/invitation`),
      /** Web: pass a File/Blob. React Native: pass `{ uri, name, type }`. JPEG/PNG/WebP, max 2 MB. */
      uploadPhoto: (gymId: string, trainerId: string, file: Blob | NativeFile, filename = "photo") => {
        const form = new FormData();
        form.append("file", file as Blob, filename);
        return request<Trainer>("PUT", `${gym(gymId)}/trainers/${id(trainerId)}/photo`, { body: form });
      },
      photo: (gymId: string, trainerId: string) => requestBlob(`${gym(gymId)}/trainers/${id(trainerId)}/photo`),
      deletePhoto: (gymId: string, trainerId: string) =>
        request<void>("DELETE", `${gym(gymId)}/trainers/${id(trainerId)}/photo`),
      availability: (gymId: string, trainerId: string) =>
        request<Availability>("GET", `${gym(gymId)}/trainers/${id(trainerId)}/availability`),
      setAvailability: (gymId: string, trainerId: string, slots: AvailabilitySlot[]) =>
        request<Availability>("PUT", `${gym(gymId)}/trainers/${id(trainerId)}/availability`, {
          body: { slots },
        }),
      timeOff: (gymId: string, trainerId: string, includePast = false) =>
        request<TimeOff[]>("GET", `${gym(gymId)}/trainers/${id(trainerId)}/time-off`, {
          query: { include_past: includePast },
        }),
      addTimeOff: (gymId: string, trainerId: string, body: TimeOffCreate) =>
        request<TimeOff>("POST", `${gym(gymId)}/trainers/${id(trainerId)}/time-off`, { body }),
      removeTimeOff: (gymId: string, trainerId: string, timeOffId: string) =>
        request<void>("DELETE", `${gym(gymId)}/trainers/${id(trainerId)}/time-off/${id(timeOffId)}`),
      members: (gymId: string, trainerId: string, params: PageParams & { include_ended?: boolean } = {}) =>
        request<Page<TrainerMemberLink>>("GET", `${gym(gymId)}/trainers/${id(trainerId)}/members`, {
          query: { ...params },
        }),
      linkMember: (gymId: string, trainerId: string, memberId: string) =>
        request<TrainerMemberLink>("POST", `${gym(gymId)}/trainers/${id(trainerId)}/members`, {
          body: { member_id: memberId },
        }),
      endLink: (gymId: string, trainerId: string, linkId: string, reason: string) =>
        request<TrainerMemberLink>("POST", `${gym(gymId)}/trainers/${id(trainerId)}/members/${id(linkId)}/end`, {
          body: { reason },
        }),
      memberTrainers: (gymId: string, memberId: string, includeEnded = false) =>
        request<TrainerMemberLink[]>("GET", `${gym(gymId)}/members/${id(memberId)}/trainers`, {
          query: { include_ended: includeEnded },
        }),
      dashboard: (gymId: string, trainerId: string) =>
        request<TrainerDashboard>("GET", `${gym(gymId)}/trainers/${id(trainerId)}/dashboard`),
      /** The signed-in trainer's own profile and dashboard. */
      mine: (gymId: string) => request<TrainerDashboard>("GET", `${gym(gymId)}/me/trainer`),
    },
    // --- Milestone 6: AI ---------------------------------------------------------------
    ai: {
      status: (gymId: string) => request<AiStatus>("GET", `${gym(gymId)}/ai/status`),
      consent: (gymId: string) => request<AiConsent>("GET", `${gym(gymId)}/me/ai/consent`),
      setConsent: (gymId: string, body: AiConsentInput) =>
        request<AiConsent>("PUT", `${gym(gymId)}/me/ai/consent`, { body }),
      myUsage: (gymId: string) => request<AiMyUsage>("GET", `${gym(gymId)}/me/ai/usage`),
      deleteMyData: (gymId: string) => request<void>("DELETE", `${gym(gymId)}/me/ai/data`),
      conversations: (gymId: string, params: PageParams & { status?: "active" | "archived" } = {}) =>
        request<Page<AiConversation>>("GET", `${gym(gymId)}/me/ai/conversations`, { query: { ...params } }),
      createConversation: (gymId: string, feature: AiFeature, title?: string) =>
        request<AiConversation>("POST", `${gym(gymId)}/me/ai/conversations`, {
          body: title ? { feature, title } : { feature },
        }),
      conversation: (gymId: string, conversationId: string) =>
        request<AiConversationDetail>("GET", `${gym(gymId)}/me/ai/conversations/${id(conversationId)}`),
      setConversationStatus: (gymId: string, conversationId: string, status: "active" | "archived") =>
        request<AiConversation>("PATCH", `${gym(gymId)}/me/ai/conversations/${id(conversationId)}`, {
          body: { status },
        }),
      deleteConversation: (gymId: string, conversationId: string) =>
        request<void>("DELETE", `${gym(gymId)}/me/ai/conversations/${id(conversationId)}`),
      sendMessage: (gymId: string, conversationId: string, content: string, requestReply = true) =>
        request<AiMessage>("POST", `${gym(gymId)}/me/ai/conversations/${id(conversationId)}/messages`, {
          body: { content, request_reply: requestReply },
        }),
      settings: (gymId: string) => request<AiSettings>("GET", `${gym(gymId)}/ai/settings`),
      updateSettings: (gymId: string, body: AiSettingsInput) =>
        request<AiSettings>("PATCH", `${gym(gymId)}/ai/settings`, { body }),
      nutritionProfile: (gymId: string) =>
        request<NutritionProfile>("GET", `${gym(gymId)}/me/ai/nutrition-profile`),
      saveNutritionProfile: (gymId: string, body: Omit<NutritionProfile, "updated_at">) =>
        request<NutritionProfile>("PUT", `${gym(gymId)}/me/ai/nutrition-profile`, { body }),
      deleteNutritionProfile: (gymId: string) =>
        request<void>("DELETE", `${gym(gymId)}/me/ai/nutrition-profile`),
    },
    knowledge: {
      list: (gymId: string, params: PageParams & { status?: string; category?: string } = {}) =>
        request<Page<KnowledgeDocument>>("GET", `${gym(gymId)}/knowledge/documents`, { query: { ...params } }),
      upload: (gymId: string, input: KnowledgeUpload) => {
        const form = new FormData();
        form.append("file", input.file as Blob, input.filename);
        form.append("title", input.title);
        form.append("category", input.category);
        form.append("audience", input.audience);
        form.append("confirm_no_personal_data", String(input.confirm_no_personal_data));
        return request<KnowledgeDocument>("POST", `${gym(gymId)}/knowledge/documents`, { body: form });
      },
      setApproval: (gymId: string, documentId: string, approved: boolean) =>
        request<KnowledgeDocument>("PUT", `${gym(gymId)}/knowledge/documents/${id(documentId)}/approval`, {
          body: { approved },
        }),
      reprocess: (gymId: string, documentId: string) =>
        request<KnowledgeDocument>("POST", `${gym(gymId)}/knowledge/documents/${id(documentId)}/reprocess`),
      remove: (gymId: string, documentId: string) =>
        request<void>("DELETE", `${gym(gymId)}/knowledge/documents/${id(documentId)}`),
      search: (gymId: string, query: string, limit = 5) =>
        request<KnowledgeSearchResult>("POST", `${gym(gymId)}/knowledge/search`, { body: { query, limit } }),
    },
    recommendations: {
      mine: (gymId: string, body: RecommendationInput) =>
        request<WorkoutRecommendation>("POST", `${gym(gymId)}/me/workout-recommendations`, { body }),
      forMember: (gymId: string, memberId: string, body: RecommendationInput) =>
        request<WorkoutRecommendation>("POST", `${gym(gymId)}/members/${id(memberId)}/workout-recommendations`, {
          body,
        }),
      myAlternatives: (gymId: string, exerciseId: string, availableEquipment: string[] | null) =>
        request<ExerciseAlternatives>("POST", `${gym(gymId)}/me/exercise-alternatives`, {
          body: { exercise_id: exerciseId, available_equipment: availableEquipment },
        }),
      myRestrictions: (gymId: string) =>
        request<TrainingRestrictions>("GET", `${gym(gymId)}/me/training-restrictions`),
      memberRestrictions: (gymId: string, memberId: string) =>
        request<TrainingRestrictions>("GET", `${gym(gymId)}/members/${id(memberId)}/training-restrictions`),
      setMemberRestrictions: (gymId: string, memberId: string, body: Omit<TrainingRestrictions, "updated_at">) =>
        request<TrainingRestrictions>("PUT", `${gym(gymId)}/members/${id(memberId)}/training-restrictions`, {
          body,
        }),
    },
    progress: {
      mine: (gymId: string, horizonWeeks = 4) =>
        request<ProgressPrediction>("GET", `${gym(gymId)}/me/progress-predictions`, {
          query: { horizon_weeks: horizonWeeks },
        }),
      forMember: (gymId: string, memberId: string, horizonWeeks = 4) =>
        request<ProgressPrediction>("GET", `${gym(gymId)}/members/${id(memberId)}/progress-predictions`, {
          query: { horizon_weeks: horizonWeeks },
        }),
    },
    trainerAssistant: {
      report: (gymId: string) => request<TrainerRoster>("GET", `${gym(gymId)}/trainer-assistant/report`),
      memberSummary: (gymId: string, memberId: string) =>
        request<TrainerMemberSummary>("GET", `${gym(gymId)}/trainer-assistant/members/${id(memberId)}/summary`),
      suggestPlan: (gymId: string, body: PlanSuggestionInput, memberId?: string) =>
        request<PlanDraftSuggestion>(
          "POST",
          memberId
            ? `${gym(gymId)}/trainer-assistant/members/${id(memberId)}/plan-suggestions`
            : `${gym(gymId)}/trainer-assistant/plan-suggestions`,
          { body },
        ),
    },
    business: {
      overview: (gymId: string, months = 6) =>
        request<BusinessOverview>("GET", `${gym(gymId)}/ai/business/overview`, { query: { months } }),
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
