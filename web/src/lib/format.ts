import type { MemberStatus, MembershipState, SubscriptionStatus } from "@gymnexus/api-client";

/**
 * Format a plain date ("2026-01-31"). Parsed as a local calendar date: `new Date("2026-01-31")`
 * would be UTC midnight and show the previous day in western time zones.
 */
export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const [year, month, day] = value.slice(0, 10).split("-").map(Number);
  if (!year || !month || !day) return value;
  return new Date(year, month - 1, day).toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

type Tone = "neutral" | "green" | "amber" | "red" | "blue";

export const MEMBER_STATUS_TONES: Record<MemberStatus, Tone> = {
  active: "green",
  inactive: "neutral",
  suspended: "red",
};

export const MEMBERSHIP_TONES: Record<MembershipState, Tone> = {
  active: "green",
  grace: "amber",
  upcoming: "blue",
  expired: "red",
  none: "neutral",
};

export const SUBSCRIPTION_TONES: Record<SubscriptionStatus, Tone> = {
  active: "green",
  grace: "amber",
  upcoming: "blue",
  expired: "red",
  cancelled: "neutral",
};
