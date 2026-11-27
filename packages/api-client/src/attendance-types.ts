/**
 * Milestone 4 contract: QR check-in, attendance history, analytics and the member app
 * (mirrors backend/app/schemas/attendance.py).
 *
 * Timestamps are UTC ISO strings; display them in the gym's time zone (`gym.timezone`) with
 * `formatInGymTime`. Eligibility is always decided by the server; clients only display it.
 */
import { isApiError } from "./errors";
import type { PageParams } from "./types";

export type AttendanceStatus = "checked_in" | "checked_out" | "auto_closed" | "voided";
export type AttendanceMethod = "qr" | "manual";

export interface AttendanceMember {
  id: string;
  member_code: string;
  full_name: string;
}

export interface AttendanceRecord {
  id: string;
  member: AttendanceMember;
  subscription_id: string | null;
  status: AttendanceStatus;
  method: AttendanceMethod;
  check_in_at: string;
  check_out_at: string | null;
  check_out_method: "manual" | "auto" | null;
  duration_seconds: number | null;
  note: string | null;
  checked_in_by_user_id: string | null;
  checked_out_by_user_id: string | null;
  correction_reason: string | null;
  corrected_at: string | null;
  void_reason: string | null;
  voided_at: string | null;
  created_at: string;
}

export interface AttendanceEvent {
  action: "check_in" | "check_out" | "auto_close" | "correct" | "void";
  actor_user_id: string | null;
  reason: string | null;
  previous: Record<string, unknown>;
  changes: Record<string, unknown>;
  occurred_at: string;
}

export interface AttendanceDetail extends AttendanceRecord {
  events: AttendanceEvent[];
}

export interface CheckInMember {
  id: string;
  member_code: string;
  full_name: string;
  has_photo: boolean;
  membership_status: string;
  plan_name: string | null;
  valid_until: string | null;
  visits_used: number | null;
  visits_allowed: number | null;
  access_restrictions: string | null;
}

export interface CheckInResult {
  record: AttendanceRecord;
  member: CheckInMember;
  message: string;
}

/** Member summary attached to a refused check-in (`error.details[0].member`). */
export interface RefusedMember {
  id: string;
  member_code: string;
  full_name: string;
  status: string;
  membership_status?: string;
  plan_name?: string | null;
  valid_until?: string | null;
  open_record_id?: string;
}

export interface Eligibility {
  allowed: boolean;
  code: string;
  message: string;
  membership_status: string;
  plan_name: string | null;
  start_date: string | null;
  end_date: string | null;
  grace_end_date: string | null;
  visits_used: number | null;
  visits_allowed: number | null;
  access_restrictions: string | null;
}

export interface QrCredential {
  /** Encode exactly this text as the QR code. Single use. */
  payload: string;
  expires_at: string;
  ttl_seconds: number;
  server_time: string;
}

export interface AttendanceListParams extends PageParams {
  q?: string;
  member_id?: string;
  status?: AttendanceStatus;
  method?: AttendanceMethod;
  date_from?: string;
  date_to?: string;
  include_voided?: boolean;
  sort?: "check_in_at" | "-check_in_at" | "member" | "-member" | "duration" | "-duration";
}

export type AttendanceExportParams = Omit<AttendanceListParams, "limit" | "offset" | "sort">;

export interface AttendanceCorrection {
  check_in_at?: string;
  check_out_at?: string;
  reason: string;
}

export interface TodayOverview {
  date: string;
  visits: number;
  unique_visitors: number;
  currently_checked_in: number;
  scans_accepted: number;
  scans_rejected: number;
}

export interface PeriodVisits {
  period: string;
  visits: number;
  unique_visitors: number;
}

export interface AttendanceAnalytics {
  date_from: string;
  date_to: string;
  total_visits: number;
  unique_visitors: number;
  repeat_visitors: number;
  average_visits_per_member: number;
  average_duration_minutes: number | null;
  scans_accepted: number;
  scans_rejected: number;
  daily: PeriodVisits[];
  weekly: PeriodVisits[];
  monthly: PeriodVisits[];
  /** Hour of day (0-23) in the gym's time zone. */
  peak_hours: { hour: number; visits: number }[];
  /** ISO weekday: 1 = Monday ... 7 = Sunday. */
  weekdays: { weekday: number; visits: number }[];
  declining_members: {
    member_id: string;
    member_code: string;
    full_name: string;
    previous_visits: number;
    recent_visits: number;
  }[];
  inactive_members: {
    member_id: string;
    member_code: string;
    full_name: string;
    last_visit_at: string | null;
  }[];
}

export interface MemberAttendanceSummary {
  total_visits: number;
  visits_last_30_days: number;
  first_visit_at: string | null;
  last_visit_at: string | null;
  average_duration_minutes: number | null;
  weekly: { week_start: string; visits: number }[];
}

export interface MemberAppAccess {
  member_id: string;
  has_login: boolean;
  login_email: string | null;
  invitation_pending: boolean;
  invitation_expires_at: string | null;
}

export interface MemberAppInvite {
  /** Shown once. Share it with the member if email delivery is disabled. */
  invite_url: string;
  email: string;
  email_delivery: "queued" | "disabled";
  expires_at: string;
}

// --- Display helpers ----------------------------------------------------------------------------

export const ATTENDANCE_STATUS_LABELS: Record<AttendanceStatus, string> = {
  checked_in: "In the gym",
  checked_out: "Checked out",
  auto_closed: "Closed automatically",
  voided: "Voided",
};

export const ATTENDANCE_METHOD_LABELS: Record<AttendanceMethod, string> = {
  qr: "QR code",
  manual: "Manual",
};

/** Messages for refusal codes returned by the scan / check-in endpoints. */
export const CHECK_IN_ERROR_MESSAGES: Record<string, string> = {
  invalid_qr: "Invalid QR code.",
  qr_expired: "QR code expired. Ask the member to show a fresh code.",
  qr_already_used: "QR code already used.",
  member_not_found: "Member not found.",
  member_suspended: "Member suspended.",
  member_inactive: "Member is inactive.",
  membership_expired: "Membership expired.",
  membership_not_started: "Membership has not started yet.",
  membership_cancelled: "Membership was cancelled.",
  no_membership: "No membership plan.",
  visit_limit_reached: "Visit limit reached.",
  already_checked_in: "Already checked in.",
  gym_not_found: "Unauthorized gym access.",
  insufficient_permissions: "Your role cannot do this.",
  rate_limited: "Too many scans. Wait a moment and try again.",
};

/** The QR text format the server issues; scanners can ignore anything else cheaply. */
export const QR_PAYLOAD_PREFIX = "gnx1.";

export function isGymNexusQr(text: string): boolean {
  return text.trim().startsWith(QR_PAYLOAD_PREFIX) && text.trim().length <= 120;
}

/** "1h 05m" / "45m" / "-" */
export function formatVisitDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "-";
  const minutes = Math.round(seconds / 60);
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return hours > 0 ? `${hours}h ${String(rest).padStart(2, "0")}m` : `${rest}m`;
}

/** Format a UTC timestamp in the gym's time zone, e.g. "27 Nov 2026, 18:05". */
export function formatInGymTime(
  iso: string | null | undefined,
  timeZone: string,
  options: { dateOnly?: boolean; timeOnly?: boolean } = {},
): string {
  if (!iso) return "-";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const parts: Intl.DateTimeFormatOptions = options.timeOnly
    ? { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }
    : options.dateOnly
      ? { day: "numeric", month: "short", year: "numeric" }
      : { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
  try {
    return new Intl.DateTimeFormat("en-GB", { ...parts, timeZone }).format(date);
  } catch {
    return new Intl.DateTimeFormat("en-GB", parts).format(date);
  }
}

/**
 * Seconds until a QR credential expires, corrected for device clock drift using the
 * server's clock at issue time (`server_time`) and the local time it was received.
 */
export function qrSecondsLeft(credential: QrCredential, receivedAtMs: number, nowMs: number = Date.now()): number {
  const skew = new Date(credential.server_time).getTime() - receivedAtMs;
  const expires = new Date(credential.expires_at).getTime() - skew;
  return Math.max(0, Math.floor((expires - nowMs) / 1000));
}

/** Refresh a little before expiry so the code on screen is always valid. */
export const QR_REFRESH_MARGIN_SECONDS = 8;

/** The member summary attached to a refused scan/check-in error, if any. */
export function refusedMember(error: unknown): RefusedMember | null {
  if (!isApiError(error)) return null;
  for (const detail of error.details as unknown[]) {
    if (detail && typeof detail === "object" && "member" in detail) {
      const member = (detail as { member?: unknown }).member;
      if (member && typeof member === "object") return member as RefusedMember;
    }
  }
  return null;
}
