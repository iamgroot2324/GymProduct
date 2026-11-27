"use client";

import {
  PAYMENT_METHOD_LABELS,
  compareMoney,
  describeError,
  formatMoney,
  isApiError,
  newIdempotencyKey,
  validateAmount,
  validateReference,
  type BillingSettings,
  type Checkout,
  type GatewayStatus,
  type Invoice,
  type ManualPaymentMethod,
  type OnlineProvider,
  type Payment,
} from "@gymnexus/api-client";
import { useState, type FormEvent } from "react";

import { Alert, Button, SelectField, TextAreaField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { daysAgo, subtractMoney } from "@/lib/finance";

const MANUAL: ManualPaymentMethod[] = ["cash", "bank_transfer", "other"];
const PROOF_TYPES = "application/pdf,image/jpeg,image/png,image/webp";

/** The amount that can still be paid: balance minus money already reserved by pending payments. */
export function payableAmount(invoice: Invoice): string {
  const available = subtractMoney(invoice.balance_due, invoice.pending_amount);
  return available.startsWith("-") || compareMoney(available, "0") === 0 ? "0.00" : available;
}

export function RecordPaymentForm({ gymId, invoice, settings, gateways, canRecord, onRecorded }: {
  gymId: string;
  invoice: Invoice;
  settings: BillingSettings;
  gateways: GatewayStatus[];
  canRecord: boolean;
  onRecorded: (payment: Payment) => void;
}) {
  const payable = payableAmount(invoice);
  const methods = MANUAL.filter((m) => settings.enabled_methods.includes(m));
  const online = gateways.filter((g) => g.configured && g.enabled_for_gym);
  const [method, setMethod] = useState<ManualPaymentMethod>(methods[0] ?? "cash");
  const [amount, setAmount] = useState(payable);
  const [label, setLabel] = useState(settings.other_method_labels[0] ?? "");
  const [reference, setReference] = useState("");
  const [paidOn, setPaidOn] = useState(daysAgo(0));
  const [notes, setNotes] = useState("");
  const [proof, setProof] = useState<File | null>(null);
  // One key per form instance: a double click or a retry after a network error can never
  // record the same payment twice (the server returns the original payment instead).
  const [idempotencyKey, setIdempotencyKey] = useState(() => newIdempotencyKey());
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [message, setMessage] = useState<{ tone: "error" | "success" | "warning"; text: string } | null>(null);
  const [busy, setBusy] = useState<"manual" | OnlineProvider | null>(null);

  if (!canRecord) return <Alert tone="warning">Your role cannot record payments.</Alert>;
  if (invoice.status === "cancelled") return <Alert tone="info">This invoice is cancelled.</Alert>;
  if (invoice.status === "paid") return <Alert tone="success">This invoice is fully paid.</Alert>;
  if (payable === "0.00") {
    return (
      <Alert tone="info">
        The remaining balance is reserved by pending payments ({formatMoney(invoice.pending_amount, invoice.currency)}).
        Approve or reject them first.
      </Alert>
    );
  }

  function validate(): boolean {
    const next: Record<string, string> = {};
    const amountError = validateAmount(amount, payable);
    if (amountError) next.amount = amountError;
    if (method === "bank_transfer") {
      const refError = validateReference(reference);
      if (refError) next.reference = refError;
    }
    if (method === "other" && !label) next.method_label = "Choose a payment method label.";
    if (proof && proof.size > 5 * 1024 * 1024) next.proof = "The proof file must be 5 MB or smaller.";
    setErrors(next);
    return Object.keys(next).length === 0;
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setMessage(null);
    if (!validate()) return;
    setBusy("manual");
    try {
      const payment = await api.invoices.recordPayment(gymId, invoice.id, {
        method,
        amount: amount.trim(),
        method_label: method === "other" ? label : null,
        reference: method === "bank_transfer" ? reference.trim() : null,
        paid_on: method === "bank_transfer" ? null : paidOn || null,
        notes: notes.trim() || null,
        idempotency_key: idempotencyKey,
      });
      if (proof && method === "bank_transfer") {
        try {
          await api.payments.uploadProof(gymId, payment.id, proof, proof.name);
        } catch (err) {
          setMessage({ tone: "warning", text: `Payment recorded, but the proof upload failed: ${describeError(err)}` });
          setIdempotencyKey(newIdempotencyKey());
          onRecorded(payment);
          return;
        }
      }
      setIdempotencyKey(newIdempotencyKey());
      onRecorded(payment);
    } catch (err) {
      if (isApiError(err) && err.status === 422) setErrors(err.fieldErrors());
      setMessage({ tone: "error", text: describeError(err) });
    } finally {
      setBusy(null);
    }
  }

  async function payOnline(provider: OnlineProvider) {
    setMessage(null);
    const amountError = validateAmount(amount, payable);
    if (amountError) {
      setErrors({ amount: amountError });
      return;
    }
    setBusy(provider);
    try {
      const started = await api.invoices.startOnlinePayment(gymId, invoice.id, {
        provider,
        amount: amount.trim(),
        idempotency_key: newIdempotencyKey(),
      });
      redirectToCheckout(started.checkout);
    } catch (err) {
      setMessage({ tone: "error", text: describeError(err) });
      setBusy(null);
    }
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-5">
      {message && <Alert tone={message.tone}>{message.text}</Alert>}
      {methods.length === 0 && online.length === 0 && (
        <Alert tone="warning">No payment methods are enabled. An owner or manager can enable them under Payment methods.</Alert>
      )}
      <div className="grid gap-5 sm:grid-cols-2">
        <TextField label={`Amount (${invoice.currency})`} name="amount" inputMode="decimal" value={amount}
          onChange={(event) => setAmount(event.target.value)} error={errors.amount}
          hint={`Payable now: ${formatMoney(payable, invoice.currency)}`} />
        {methods.length > 0 && (
          <SelectField label="Method" name="method" value={method}
            onChange={(event) => setMethod(event.target.value as ManualPaymentMethod)}
            options={methods.map((m) => ({ value: m, label: PAYMENT_METHOD_LABELS[m] }))} />
        )}
        {method === "other" && (
          <SelectField label="Payment type" name="method_label" value={label} error={errors.method_label}
            onChange={(event) => setLabel(event.target.value)}
            options={settings.other_method_labels.map((l) => ({ value: l, label: l }))} />
        )}
        {method === "bank_transfer" ? (
          <TextField label="Bank transaction reference" name="reference" value={reference} maxLength={100}
            onChange={(event) => setReference(event.target.value)} error={errors.reference}
            hint="Required. Stays pending until a manager verifies it against the bank statement." />
        ) : (
          <TextField label="Paid on" name="paid_on" type="date" value={paidOn} max={daysAgo(0)}
            onChange={(event) => setPaidOn(event.target.value)} error={errors.paid_on} />
        )}
        {method === "bank_transfer" && (
          <div className="space-y-1.5">
            <label htmlFor="proof" className="block text-sm font-medium">Transfer proof (optional)</label>
            <input id="proof" type="file" accept={PROOF_TYPES}
              onChange={(event) => setProof(event.target.files?.[0] ?? null)}
              className="block w-full text-sm file:mr-3 file:rounded-md file:border-0 file:bg-zinc-100 file:px-3 file:py-2 file:text-sm dark:file:bg-zinc-800" />
            <p className="text-xs text-zinc-500">{errors.proof ?? "PDF, JPEG, PNG or WebP, up to 5 MB."}</p>
          </div>
        )}
      </div>
      <TextAreaField label="Notes (optional)" name="notes" value={notes} maxLength={500}
        onChange={(event) => setNotes(event.target.value)} />
      <div className="flex flex-wrap items-center gap-2">
        {methods.length > 0 && (
          <Button type="submit" loading={busy === "manual"} disabled={busy !== null}>
            {method === "bank_transfer" ? "Record transfer (pending verification)" : "Record payment"}
          </Button>
        )}
        {online.map((g) => (
          <Button key={g.provider} variant="secondary" loading={busy === g.provider} disabled={busy !== null}
            onClick={() => void payOnline(g.provider)}>
            Pay with {PAYMENT_METHOD_LABELS[g.provider]}
            {g.environment === "sandbox" && " (sandbox)"}
          </Button>
        ))}
      </div>
      {online.length > 0 && (
        <p className="text-xs text-zinc-500">
          Online payments open the provider&apos;s checkout. They count as paid only after GymNexus verifies them
          with the provider — never from the browser redirect alone.
        </p>
      )}
    </form>
  );
}

/** Send the browser to the provider. eSewa needs a form POST with signed fields; Khalti a GET. */
function redirectToCheckout(checkout: Checkout) {
  if (checkout.method === "GET") {
    window.location.assign(checkout.url);
    return;
  }
  const form = document.createElement("form");
  form.method = "POST";
  form.action = checkout.url;
  form.style.display = "none";
  for (const [name, value] of Object.entries(checkout.fields)) {
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = name;
    input.value = value;
    form.appendChild(input);
  }
  document.body.appendChild(form);
  form.submit();
}
