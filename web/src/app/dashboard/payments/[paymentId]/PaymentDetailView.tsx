"use client";

import {
  PAYMENT_METHOD_LABELS,
  PAYMENT_OUTCOME_MESSAGES,
  PAYMENT_STATUS_LABELS,
  describeError,
  formatMoney,
  hasPermission,
  isApiError,
  validateAmount,
  validateReason,
  type PaymentDetail,
  type PaymentReturnOutcome,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";

import { FinanceTabs } from "@/components/finance/FinanceTabs";
import { PdfActions } from "@/components/finance/PdfActions";
import { ReviewActions } from "@/components/finance/ReviewActions";
import { Alert, Badge, Button, Card, FullPageSpinner, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { PAYMENT_STATUS_TONES, formatDateTime, inputClass, linkClass } from "@/lib/finance";
import { useApiData } from "@/lib/use-api-data";

const ONLINE = new Set(["esewa", "khalti"]);

export function PaymentDetailView() {
  const { paymentId } = useParams<{ paymentId: string }>();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const can = (permission: Parameters<typeof hasPermission>[1]) => hasPermission(activeMembership, permission);
  const payment = useApiData(can("payments:read") ? `payment:${gymId}:${paymentId}` : null, () =>
    api.payments.get(gymId, paymentId),
  );
  const [notice, setNotice] = useState<{ tone: "success" | "info" | "warning"; text: string } | null>(null);

  if (!activeMembership) return null;
  if (!can("payments:read")) return <Alert tone="warning">Your role does not include access to payments.</Alert>;
  if (payment.error) {
    return (
      <div className="space-y-4">
        <FinanceTabs />
        <Alert tone="error">{payment.error}</Alert>
      </div>
    );
  }
  if (!payment.data) return <FullPageSpinner label="Loading payment…" />;
  const p = payment.data;
  const online = ONLINE.has(p.method);
  const refundable = (p.status === "completed" || p.status === "partially_refunded") && p.net_amount !== "0.00";
  const done = (text: string, tone: "success" | "info" | "warning" = "success") => {
    setNotice({ tone, text });
    payment.reload();
  };

  return (
    <div className="space-y-6">
      <FinanceTabs />
      <Link href="/dashboard/payments" className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">
        ← Payments
      </Link>
      {notice && <Alert tone={notice.tone}>{notice.text}</Alert>}

      <Card>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-2xl font-bold tracking-tight">
                {p.receipt_number ? `Receipt ${p.receipt_number}` : "Payment"}
              </h1>
              <Badge tone={PAYMENT_STATUS_TONES[p.status]}>{PAYMENT_STATUS_LABELS[p.status]}</Badge>
            </div>
            <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
              {p.method === "other" && p.method_label ? p.method_label : PAYMENT_METHOD_LABELS[p.method]} ·{" "}
              <Link href={`/dashboard/members/${p.member.id}`} className={linkClass}>{p.member.full_name}</Link>{" "}
              ({p.member.member_code}) · invoice{" "}
              <Link href={`/dashboard/invoices/${p.invoice_id}`} className={linkClass}>{p.invoice_number}</Link>
            </p>
          </div>
          <div className="text-right">
            <p className="text-3xl font-bold tabular-nums">{formatMoney(p.amount, p.currency)}</p>
            {p.refunded_amount !== "0.00" && (
              <p className="text-sm text-zinc-600 dark:text-zinc-400">
                Refunded {formatMoney(p.refunded_amount)} · net {formatMoney(p.net_amount, p.currency)}
              </p>
            )}
          </div>
        </div>
        {p.status === "pending" && (
          <div className="mt-4">
            <Alert tone="warning">
              {online
                ? "Waiting for the payment provider to confirm. This payment is not counted as revenue until verified."
                : "Awaiting verification. This transfer is not counted as revenue until approved."}
            </Alert>
          </div>
        )}
        {p.failure_reason && (
          <p className="mt-4 rounded-md bg-zinc-100 px-3 py-2 text-sm dark:bg-zinc-800">{p.failure_reason}</p>
        )}
        <dl className="mt-6 grid gap-4 text-sm sm:grid-cols-2 lg:grid-cols-3">
          <Detail label="Paid at" value={formatDateTime(p.paid_at)} />
          <Detail label="Recorded" value={formatDateTime(p.created_at)} />
          <Detail label="Verified" value={p.verified_at ? formatDateTime(p.verified_at) : null} />
          <Detail label="Bank reference" value={p.reference} />
          <Detail label="Provider reference" value={p.provider_reference} />
          <Detail label="Provider transaction" value={p.provider_transaction_id} />
          <Detail label="Notes" value={p.notes} />
        </dl>
      </Card>

      <div className="grid gap-6 lg:grid-cols-2">
        {p.status === "pending" && p.method === "bank_transfer" && can("payments:verify") && (
          <Card title="Verify transfer" description="Approve only after the money is visible in your bank account.">
            <ReviewActions gymId={gymId} payment={p} onDone={(text) => done(text)} />
          </Card>
        )}
        {p.status === "pending" && !online && can("payments:record") && (
          <CancelPending gymId={gymId} payment={p} onDone={() => done("Pending payment cancelled.", "info")} />
        )}
        {online && (p.status === "pending" || p.status === "failed") && can("payments:record") && (
          <VerifyWithProvider gymId={gymId} payment={p} onDone={(text, tone) => done(text, tone)} />
        )}
        {refundable && can("payments:refund") && (
          <RefundForm gymId={gymId} payment={p} onDone={() => done("Refund recorded.")} />
        )}
        {p.method === "bank_transfer" && (
          <ProofCard gymId={gymId} payment={p} canUpload={can("payments:record") && p.status === "pending"}
            onUploaded={() => done("Proof uploaded.")} />
        )}
        {p.receipt_number && (
          <Card title="Receipt" description={`Receipt ${p.receipt_number}`} className="lg:col-span-2">
            <PdfActions label="receipt" filename={`${p.receipt_number}.pdf`}
              load={() => api.payments.receiptPdf(gymId, p.id)} />
          </Card>
        )}
      </div>

      <Card title="Refund history">
        {p.refunds.length === 0 ? (
          <p className="text-sm text-zinc-500">No refunds.</p>
        ) : (
          <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
            {p.refunds.map((r) => (
              <li key={r.id} className="flex flex-wrap justify-between gap-3 py-3">
                <div>
                  <p className="font-medium">{r.reason}</p>
                  <p className="text-xs text-zinc-500">
                    {formatDateTime(r.refunded_at)}
                    {r.reference && ` · ref ${r.reference}`}
                  </p>
                </div>
                <span className="tabular-nums">−{formatMoney(r.amount, p.currency)}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}

function Detail({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div>
      <dt className="text-zinc-500 dark:text-zinc-400">{label}</dt>
      <dd className="mt-0.5 font-medium break-words">{value || "—"}</dd>
    </div>
  );
}

function CancelPending({ gymId, payment, onDone }: { gymId: string; payment: PaymentDetail; onDone: () => void }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function submit() {
    const problem = validateReason(reason);
    if (problem) return setError(problem);
    setBusy(true);
    setError(null);
    try {
      await api.payments.cancel(gymId, payment.id, reason.trim());
      onDone();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card title="Cancel this pending payment" description="For entries recorded by mistake. The record is kept for audit.">
      <div className="flex flex-wrap gap-2">
        <label className="min-w-48 flex-1">
          <span className="sr-only">Cancellation reason</span>
          <input value={reason} maxLength={300} onChange={(event) => setReason(event.target.value)}
            placeholder="Reason (required)" className={inputClass} />
        </label>
        <Button variant="danger" loading={busy} onClick={() => void submit()}>Cancel payment</Button>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-red-600">{error}</p>}
    </Card>
  );
}

function VerifyWithProvider({ gymId, payment, onDone }: {
  gymId: string;
  payment: PaymentDetail;
  onDone: (text: string, tone: "success" | "info" | "warning") => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function verify() {
    setBusy(true);
    setError(null);
    try {
      const result = await api.payments.verify(gymId, payment.id);
      const text = PAYMENT_OUTCOME_MESSAGES[result.outcome as PaymentReturnOutcome] ?? `Provider check: ${result.outcome}`;
      onDone(text, result.payment.status === "completed" ? "success" : "info");
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card title="Check with the provider"
      description={`Asks ${PAYMENT_METHOD_LABELS[payment.method]} for the authoritative status of this payment.`}>
      <Button variant="secondary" loading={busy} onClick={() => void verify()}>Verify now</Button>
      {error && <p role="alert" className="mt-2 text-sm text-red-600">{error}</p>}
    </Card>
  );
}

function RefundForm({ gymId, payment, onDone }: { gymId: string; payment: PaymentDetail; onDone: () => void }) {
  const [amount, setAmount] = useState(payment.net_amount);
  const [reason, setReason] = useState("");
  const [reference, setReference] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const online = ONLINE.has(payment.method);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next: Record<string, string> = {};
    const amountError = validateAmount(amount, payment.net_amount);
    if (amountError) next.amount = amountError;
    const reasonError = validateReason(reason);
    if (reasonError) next.reason = reasonError;
    setErrors(next);
    if (Object.keys(next).length) return;
    setBusy(true);
    setError(null);
    try {
      await api.payments.refund(gymId, payment.id, {
        amount: amount.trim(),
        reason: reason.trim(),
        reference: reference.trim() || null,
      });
      setReason("");
      setReference("");
      onDone();
    } catch (err) {
      if (isApiError(err) && err.status === 422) setErrors(err.fieldErrors());
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Refund" description={`Up to ${formatMoney(payment.net_amount, payment.currency)} can be refunded.`}>
      <form onSubmit={submit} noValidate className="space-y-4">
        {online && (
          <Alert tone="info">
            Return the money in the {PAYMENT_METHOD_LABELS[payment.method]} merchant dashboard first, then record the
            refund here.
          </Alert>
        )}
        {error && <Alert tone="error">{error}</Alert>}
        <div className="grid gap-4 sm:grid-cols-2">
          <TextField label={`Amount (${payment.currency})`} name="refund_amount" inputMode="decimal" value={amount}
            onChange={(event) => setAmount(event.target.value)} error={errors.amount} />
          <TextField label="Reference (optional)" name="refund_reference" value={reference} maxLength={100}
            onChange={(event) => setReference(event.target.value)} error={errors.reference} />
        </div>
        <TextField label="Reason" name="refund_reason" value={reason} maxLength={300}
          onChange={(event) => setReason(event.target.value)} error={errors.reason} />
        <Button type="submit" variant="danger" loading={busy}>Record refund</Button>
      </form>
    </Card>
  );
}

function ProofCard({ gymId, payment, canUpload, onUploaded }: {
  gymId: string;
  payment: PaymentDetail;
  canUpload: boolean;
  onUploaded: () => void;
}) {
  const [proof, setProof] = useState<{ url: string; type: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => () => {
    if (proof) URL.revokeObjectURL(proof.url);
  }, [proof]);

  async function show() {
    setBusy(true);
    setError(null);
    try {
      const blob = await api.payments.proof(gymId, payment.id);
      setProof({ url: URL.createObjectURL(blob), type: blob.type });
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  async function upload(file: File | undefined) {
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) return setError("The proof file must be 5 MB or smaller.");
    setBusy(true);
    setError(null);
    try {
      await api.payments.uploadProof(gymId, payment.id, file, file.name);
      setProof(null);
      onUploaded();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Transfer proof" description={payment.has_proof ? "Uploaded by staff." : "No proof uploaded."}>
      <div className="flex flex-wrap items-center gap-3">
        {payment.has_proof && !proof && (
          <Button variant="secondary" loading={busy} onClick={() => void show()}>View proof</Button>
        )}
        {canUpload && (
          <label className="text-sm">
            <span className="mb-1 block font-medium">{payment.has_proof ? "Replace proof" : "Upload proof"}</span>
            <input type="file" accept="application/pdf,image/jpeg,image/png,image/webp" disabled={busy}
              onChange={(event) => void upload(event.target.files?.[0])}
              className="block text-sm file:mr-3 file:rounded-md file:border-0 file:bg-zinc-100 file:px-3 file:py-2 dark:file:bg-zinc-800" />
          </label>
        )}
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-red-600">{error}</p>}
      {proof && (
        <div className="mt-4">
          {proof.type === "application/pdf" ? (
            <iframe src={proof.url} title="Transfer proof" className="h-96 w-full rounded border border-zinc-200 dark:border-zinc-800" />
          ) : (
            // eslint-disable-next-line @next/next/no-img-element -- local blob URL
            <img src={proof.url} alt="Bank transfer proof" className="max-h-96 rounded border border-zinc-200 dark:border-zinc-800" />
          )}
        </div>
      )}
    </Card>
  );
}
