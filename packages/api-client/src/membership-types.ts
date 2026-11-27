/**
 * Milestone 2 contract: members, membership plans and subscriptions
 * (mirrors backend/app/schemas/{member,plan,subscription}.py).
 */
import type { PageParams } from "./types";

/**
 * Money is always a decimal string with 2 places (e.g. "1499.99"), exactly as the API sends
 * it. Never convert it to a JavaScript number for arithmetic.
 */
export type Money = string;

// --- Members --------------------------------------------------------------------------------

export type MemberStatus = "active" | "inactive" | "suspended";
export type Gender = "female" | "male" | "non_binary" | "other" | "prefer_not_to_say";
export type MembershipState = "active" | "grace" | "upcoming" | "expired" | "none";

export interface MembershipSummary {
  status: MembershipState;
  subscription_id: string | null;
  plan_name: string | null;
  start_date: string | null;
  end_date: string | null;
}

/** A gym customer. Contact fields are null when the caller's role may not see them. */
export interface GymMember {
  id: string;
  member_code: string;
  full_name: string;
  email: string | null;
  phone: string | null;
  address: string | null;
  date_of_birth: string | null;
  gender: Gender | null;
  emergency_contact_name: string | null;
  emergency_contact_phone: string | null;
  joined_on: string;
  status: MemberStatus;
  status_reason: string | null;
  status_changed_at: string | null;
  has_photo: boolean;
  notes: string | null;
  contact_visible: boolean;
  membership: MembershipSummary;
  created_at: string;
  updated_at: string;
}

export interface MemberCreate {
  full_name: string;
  email?: string | null;
  phone?: string | null;
  date_of_birth?: string | null;
  gender?: Gender | null;
  address?: string | null;
  emergency_contact_name?: string | null;
  emergency_contact_phone?: string | null;
  joined_on?: string | null;
  member_code?: string | null;
  notes?: string | null;
}

export type MemberUpdate = Partial<Omit<MemberCreate, "member_code">>;

export type MemberSort =
  | "full_name"
  | "-full_name"
  | "joined_on"
  | "-joined_on"
  | "member_code"
  | "-member_code"
  | "created_at"
  | "-created_at";

export interface MemberListParams extends PageParams {
  q?: string;
  status?: MemberStatus;
  joined_from?: string;
  joined_to?: string;
  membership?: "active" | "expired" | "none";
  sort?: MemberSort;
}

export interface MemberStats {
  total: number;
  active: number;
  inactive: number;
  suspended: number;
  new_this_month: number;
  active_memberships: number;
  expired_memberships: number;
  expiring_soon: number;
  active_subscriptions: number;
}

// --- Membership plans ------------------------------------------------------------------------

export type DurationUnit = "days" | "weeks" | "months" | "years";

export interface MembershipPlan {
  id: string;
  name: string;
  description: string | null;
  price: Money;
  currency: string;
  duration_value: number;
  duration_unit: DurationUnit;
  grace_period_days: number;
  max_visits: number | null;
  access_restrictions: string | null;
  benefits: string[];
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface PlanCreate {
  name: string;
  description?: string | null;
  price: Money;
  currency?: string | null;
  duration_value: number;
  duration_unit: DurationUnit;
  grace_period_days?: number;
  max_visits?: number | null;
  access_restrictions?: string | null;
  benefits?: string[];
  is_active?: boolean;
}

export type PlanUpdate = Partial<Omit<PlanCreate, "is_active">>;

export interface PlanListParams extends PageParams {
  q?: string;
  is_active?: boolean;
  duration_unit?: DurationUnit;
  sort?: "name" | "-name" | "price" | "-price" | "created_at" | "-created_at";
}

export interface PlanTemplate {
  key: string;
  name: string;
  duration_value: number;
  duration_unit: DurationUnit;
}

export interface PlanQuote {
  plan_id: string;
  start_date: string;
  end_date: string;
  grace_end_date: string;
  price: Money;
  discount_amount: Money;
  final_amount: Money;
  currency: string;
}

// --- Subscriptions -----------------------------------------------------------------------------

export type SubscriptionStatus = "upcoming" | "active" | "grace" | "expired" | "cancelled";
/** Subscriptions are created unpaid; recording payments arrives in a later milestone. */
export type PaymentStatus = "unpaid" | "partially_paid" | "paid" | "waived";

export interface Subscription {
  id: string;
  member: { id: string; member_code: string; full_name: string };
  plan_id: string;
  plan_name: string;
  duration_value: number;
  duration_unit: DurationUnit;
  grace_period_days: number;
  start_date: string;
  end_date: string;
  grace_end_date: string;
  price: Money;
  discount_amount: Money;
  final_amount: Money;
  currency: string;
  payment_status: PaymentStatus;
  status: SubscriptionStatus;
  renewed_from_id: string | null;
  cancelled_at: string | null;
  cancellation_reason: string | null;
  created_at: string;
}

export interface SubscriptionCreate {
  plan_id: string;
  start_date?: string | null;
  discount_amount?: Money;
}

export interface SubscriptionRenew {
  plan_id?: string | null;
  start_date?: string | null;
  discount_amount?: Money;
}

export interface SubscriptionListParams extends PageParams {
  status?: SubscriptionStatus;
  plan_id?: string;
  expiring_within_days?: number;
}

// --- Display labels ------------------------------------------------------------------------------

export const MEMBER_STATUS_LABELS: Record<MemberStatus, string> = {
  active: "Active",
  inactive: "Inactive",
  suspended: "Suspended",
};

export const SUBSCRIPTION_STATUS_LABELS: Record<SubscriptionStatus, string> = {
  upcoming: "Upcoming",
  active: "Active",
  grace: "Grace period",
  expired: "Expired",
  cancelled: "Cancelled",
};

export const MEMBERSHIP_STATE_LABELS: Record<MembershipState, string> = {
  active: "Active",
  grace: "Grace period",
  upcoming: "Starts soon",
  expired: "Expired",
  none: "No plan",
};

export const GENDER_LABELS: Record<Gender, string> = {
  female: "Female",
  male: "Male",
  non_binary: "Non-binary",
  other: "Other",
  prefer_not_to_say: "Prefer not to say",
};

/** "1 months" -> "1 month"; "3 months" stays plural. */
export function formatDuration(value: number, unit: string): string {
  const singular = unit.endsWith("s") ? unit.slice(0, -1) : unit;
  return `${value} ${value === 1 ? singular : unit}`;
}
