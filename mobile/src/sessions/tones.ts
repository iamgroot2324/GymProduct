import type { BookingState } from "@gymnexus/api-client";

export const BOOKING_TONE: Record<BookingState, "warning" | "success" | "info" | "neutral" | "danger"> = {
  pending_confirmation: "warning",
  confirmed: "success",
  completed: "info",
  cancelled: "neutral",
  no_show: "danger",
};
