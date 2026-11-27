import type { InvoiceStatus, PaymentRecordStatus } from "@gymnexus/api-client";

type Tone = "neutral" | "success" | "warning" | "danger" | "info";

export const INVOICE_TONE: Record<InvoiceStatus, Tone> = {
  draft: "neutral",
  issued: "info",
  partially_paid: "warning",
  paid: "success",
  overdue: "danger",
  cancelled: "neutral",
};

export const PAYMENT_TONE: Record<PaymentRecordStatus, Tone> = {
  pending: "warning",
  completed: "success",
  failed: "danger",
  cancelled: "neutral",
  refunded: "neutral",
  partially_refunded: "info",
};

/** ISO timestamp -> "27 Nov 2026, 14:05" in the device's time zone. */
export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  return `${date.getDate()} ${months[date.getMonth()]} ${date.getFullYear()}, ${hh}:${mm}`;
}

/** True when a decimal money string is greater than zero (no floating point). */
export function isPositive(amount: string): boolean {
  return /[1-9]/.test(amount) && !amount.trim().startsWith("-");
}
