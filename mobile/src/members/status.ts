import type { MembershipState, MemberStatus, SubscriptionStatus } from "@gymnexus/api-client";

type Tone = "neutral" | "success" | "warning" | "danger" | "info";

export const MEMBER_STATUS_TONE: Record<MemberStatus, Tone> = {
  active: "success",
  inactive: "neutral",
  suspended: "danger",
};

export const MEMBERSHIP_TONE: Record<MembershipState, Tone> = {
  active: "success",
  grace: "warning",
  upcoming: "info",
  expired: "danger",
  none: "neutral",
};

export const SUBSCRIPTION_TONE: Record<SubscriptionStatus, Tone> = {
  upcoming: "info",
  active: "success",
  grace: "warning",
  expired: "danger",
  cancelled: "neutral",
};

/** "2026-02-27" -> "27 Feb 2026" without time-zone shifts (dates are calendar days). */
export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const [year, month, day] = value.slice(0, 10).split("-");
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const name = months[Number(month) - 1];
  return year && name && day ? `${Number(day)} ${name} ${year}` : value;
}
