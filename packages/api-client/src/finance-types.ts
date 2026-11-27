/**
 * Milestone 3 contract: invoices, payments, refunds, online checkout, financial reports and
 * notifications (mirrors backend/app/schemas/finance.py).
 *
 * Money is always a decimal string ("1499.99"), never a JavaScript number. Compare and add
 * money on the server; the UI only formats it.
 */
import type { Money } from "./membership-types";
import type { PageParams } from "./types";

export type PaymentMethod = "cash" | "bank_transfer" | "esewa" | "khalti" | "other";
export type ManualPaymentMethod = "cash" | "bank_transfer" | "other";
export type OnlineProvider = "esewa" | "khalti";
export type PaymentRecordStatus =
  | "pending"
  | "completed"
  | "failed"
  | "cancelled"
  | "refunded"
  | "partially_refunded";
/** "overdue" is derived by the server (open and past due); it is never stored. */
export type InvoiceStatus = "draft" | "issued" | "partially_paid" | "paid" | "overdue" | "cancelled";

// --- Settings ---------------------------------------------------------------------------------

export interface BillingSettings {
  business_name: string | null;
  business_address: string | null;
  tax_id_label: string;
  tax_id: string | null;
  tax_label: string;
  /** Percentage, e.g. "13.00". Configured per gym, never hardcoded. */
  tax_rate: Money;
  invoice_prefix: string;
  receipt_prefix: string;
  invoice_due_days: number;
  invoice_footer: string | null;
  bank_details: string | null;
  enabled_methods: PaymentMethod[];
  other_method_labels: string[];
  reminders_enabled: boolean;
  email_reminders_enabled: boolean;
  expiry_reminder_days: number;
  due_reminder_days: number;
}

export type BillingSettingsUpdate = Partial<BillingSettings>;

export interface GatewayStatus {
  provider: OnlineProvider;
  /** Server has credentials for this provider (secrets are never sent to clients). */
  configured: boolean;
  environment: "sandbox" | "production";
  enabled_for_gym: boolean;
  documentation: string;
}

// --- Invoices ---------------------------------------------------------------------------------

export interface InvoiceItem {
  description: string;
  quantity: number;
  unit_price: Money;
  discount: Money;
  line_total: Money;
  period_start: string | null;
  period_end: string | null;
}

/** Member, business and tax details are snapshots taken when the invoice was issued. */
export interface Invoice {
  id: string;
  invoice_number: string;
  status: InvoiceStatus;
  member_id: string;
  member_name: string;
  member_code: string;
  member_email: string | null;
  member_phone: string | null;
  subscription_id: string | null;
  issue_date: string;
  due_date: string;
  currency: string;
  subtotal: Money;
  discount_total: Money;
  taxable_amount: Money;
  tax_label: string;
  tax_rate: Money;
  tax_amount: Money;
  total: Money;
  /** Net of refunds. */
  amount_paid: Money;
  balance_due: Money;
  /** Pending bank transfers / online checkouts: reserved, NOT paid. */
  pending_amount: Money;
  business_name: string;
  business_address: string | null;
  tax_id_label: string;
  tax_id: string | null;
  notes: string | null;
  footer: string | null;
  cancelled_at: string | null;
  cancellation_reason: string | null;
  created_at: string;
  items?: InvoiceItem[];
}

export interface InvoiceListParams extends PageParams {
  status?: InvoiceStatus;
  member_id?: string;
  q?: string;
  date_from?: string;
  date_to?: string;
  outstanding?: boolean;
}

export interface InvoiceUpdate {
  due_date?: string;
  notes?: string | null;
}

// --- Payments ---------------------------------------------------------------------------------

export interface PaymentMember {
  id: string;
  member_code: string;
  full_name: string;
}

export interface Payment {
  id: string;
  member: PaymentMember;
  invoice_id: string;
  invoice_number: string;
  subscription_id: string | null;
  method: PaymentMethod;
  method_label: string | null;
  status: PaymentRecordStatus;
  amount: Money;
  refunded_amount: Money;
  net_amount: Money;
  currency: string;
  reference: string | null;
  provider_reference: string | null;
  provider_transaction_id: string | null;
  receipt_number: string | null;
  paid_at: string | null;
  notes: string | null;
  failure_reason: string | null;
  has_proof: boolean;
  recorded_by_user_id: string | null;
  verified_by_user_id: string | null;
  verified_at: string | null;
  created_at: string;
}

export interface Refund {
  id: string;
  amount: Money;
  reason: string;
  reference: string | null;
  refunded_at: string;
  refunded_by_user_id: string | null;
}

export interface PaymentDetail extends Payment {
  refunds: Refund[];
}

export interface PaymentCreate {
  method: ManualPaymentMethod;
  amount: Money;
  /** Required for "other" (one of the gym's configured labels). */
  method_label?: string | null;
  /** Required for bank transfers (unique per gym). */
  reference?: string | null;
  /** Cash/other only; defaults to today. */
  paid_on?: string | null;
  notes?: string | null;
  /** Generate once per form submission; retries with the same key never double-charge. */
  idempotency_key?: string | null;
}

export interface OnlinePaymentCreate {
  provider: OnlineProvider;
  /** Defaults to the full balance. */
  amount?: Money | null;
  idempotency_key?: string | null;
}

export interface RefundCreate {
  amount: Money;
  reason: string;
  reference?: string | null;
}

export interface PaymentListParams extends PageParams {
  status?: PaymentRecordStatus;
  method?: PaymentMethod;
  member_id?: string;
  invoice_id?: string;
  q?: string;
  date_from?: string;
  date_to?: string;
}

export interface Checkout {
  /** POST: auto-submit an HTML form with `fields` to `url`. GET: navigate to `url`. */
  method: "GET" | "POST";
  url: string;
  fields: Record<string, string>;
}

export interface OnlineCheckout {
  payment: Payment;
  checkout: Checkout;
}

export interface VerifyResult {
  payment: Payment;
  outcome: string;
}

/** Outcomes the API reports on /payments/result?outcome=... after a provider redirect. */
export type PaymentReturnOutcome =
  | "completed"
  | "completed_late"
  | "pending"
  | "failed"
  | "already_final"
  | "amount_mismatch"
  | "late_completion_review"
  | "invalid_signature"
  | "invalid_callback"
  | "unknown_payment"
  | "provider_unreachable"
  | "not_configured";

// --- Reports ----------------------------------------------------------------------------------

export interface MethodBreakdown {
  method: string;
  label: string | null;
  count: number;
  gross: Money;
  net: Money;
}

export interface PlanRevenue {
  plan_name: string;
  payments: number;
  net: Money;
}

/** Collected = completed payments only. Pending money is reported separately, never as revenue. */
export interface FinanceSummary {
  currency: string;
  date_from: string;
  date_to: string;
  collected_gross: Money;
  refunded: Money;
  collected_net: Money;
  successful_transactions: number;
  net_today: Money;
  net_this_week: Money;
  net_this_month: Money;
  invoiced: Money;
  outstanding: Money;
  overdue: Money;
  pending_bank_transfers: number;
  pending_bank_transfer_amount: Money;
  pending_online_payments: number;
  methods: MethodBreakdown[];
  top_plans: PlanRevenue[];
}

export interface RevenuePoint {
  period: string;
  collected: Money;
  refunded: Money;
  net: Money;
  transactions: number;
}

export interface DateRange {
  date_from?: string;
  date_to?: string;
}

// --- Notifications ----------------------------------------------------------------------------

export type NotificationKind =
  | "membership_expiring"
  | "membership_expired"
  | "invoice_due_soon"
  | "invoice_overdue"
  | "payment_failed";

export interface AppNotification {
  id: string;
  member_id: string | null;
  kind: NotificationKind | string;
  channel: "in_app" | "email";
  subject: string;
  body: string;
  status: "pending" | "sent" | "failed" | "skipped";
  attempts: number;
  last_error: string | null;
  related_type: string | null;
  related_id: string | null;
  created_at: string;
  sent_at: string | null;
  read_at: string | null;
}

export interface NotificationListParams extends PageParams {
  channel?: "in_app" | "email";
  unread?: boolean;
  member_id?: string;
}

export interface NotificationPreference {
  member_id: string;
  email_reminders: boolean;
  consent_recorded_at: string | null;
}

export interface ReminderRunResult {
  created: number;
  emails_queued: number;
  emails_sent: number;
  emails_failed: number;
  disabled: number;
}

// --- Display helpers --------------------------------------------------------------------------

export const PAYMENT_METHOD_LABELS: Record<PaymentMethod, string> = {
  cash: "Cash",
  bank_transfer: "Bank transfer",
  esewa: "eSewa",
  khalti: "Khalti",
  other: "Other",
};

export const PAYMENT_STATUS_LABELS: Record<PaymentRecordStatus, string> = {
  pending: "Pending",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
  refunded: "Refunded",
  partially_refunded: "Partially refunded",
};

export const INVOICE_STATUS_LABELS: Record<InvoiceStatus, string> = {
  draft: "Draft",
  issued: "Issued",
  partially_paid: "Partially paid",
  paid: "Paid",
  overdue: "Overdue",
  cancelled: "Cancelled",
};

export const PAYMENT_OUTCOME_MESSAGES: Record<PaymentReturnOutcome, string> = {
  completed: "Payment confirmed by the provider. Thank you!",
  completed_late: "Payment confirmed by the provider. Thank you!",
  already_final: "This payment was already processed.",
  pending: "The provider has not confirmed this payment yet. It will update automatically.",
  failed: "The payment was not completed. No money was collected.",
  amount_mismatch: "The provider reported a different amount. Staff will review this payment.",
  late_completion_review: "The provider reported this payment late. Staff will review it.",
  invalid_signature: "This payment response could not be verified and was ignored.",
  invalid_callback: "This payment response was not valid.",
  unknown_payment: "We could not find this payment.",
  provider_unreachable: "The payment provider could not be reached. We will check again shortly.",
  not_configured: "Online payments are not available right now.",
};

/** A random key for one form submission (Idempotency-Key semantics). */
export function newIdempotencyKey(): string {
  const cryptoApi = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto;
  if (cryptoApi?.randomUUID) return cryptoApi.randomUUID();
  return `k${Date.now().toString(36)}${Math.random().toString(36).slice(2, 12)}`;
}
