"use client";

import {
  INVOICE_STATUS_LABELS,
  describeError,
  formatMoney,
  hasPermission,
  isApiError,
  validateReason,
  type Invoice,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type FormEvent, type ReactNode } from "react";

import { FinanceTabs } from "@/components/finance/FinanceTabs";
import { PaymentsTable } from "@/components/finance/PaymentsTable";
import { PdfActions } from "@/components/finance/PdfActions";
import { RecordPaymentForm } from "@/components/finance/RecordPaymentForm";
import { Alert, Badge, Button, Card, FullPageSpinner, TextAreaField, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { INVOICE_STATUS_TONES, formatDateTime, inputClass, linkClass } from "@/lib/finance";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

export function InvoiceDetailView() {
  const { invoiceId } = useParams<{ invoiceId: string }>();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const can = (permission: Parameters<typeof hasPermission>[1]) => hasPermission(activeMembership, permission);

  const invoice = useApiData(can("invoices:read") ? `invoice:${gymId}:${invoiceId}` : null, () =>
    api.invoices.get(gymId, invoiceId),
  );
  const payments = useApiData(can("payments:read") ? `invoice-payments:${gymId}:${invoiceId}` : null, () =>
    api.invoices.payments(gymId, invoiceId),
  );
  const settings = useApiData(can("payments:record") ? `billing:${gymId}` : null, () => api.finance.settings(gymId));
  const gateways = useApiData(can("payments:record") ? `gateways:${gymId}` : null, () => api.finance.gateways(gymId));
  const [notice, setNotice] = useState<string | null>(null);

  if (!activeMembership) return null;
  if (!can("invoices:read")) return <Alert tone="warning">Your role does not include access to invoices.</Alert>;
  if (invoice.error) {
    return (
      <div className="space-y-4">
        <FinanceTabs />
        <Alert tone="error">{invoice.error}</Alert>
      </div>
    );
  }
  if (!invoice.data) return <FullPageSpinner label="Loading invoice…" />;
  const inv = invoice.data;
  const refresh = (text?: string) => {
    if (text) setNotice(text);
    invoice.reload();
    payments.reload();
  };
  const open = inv.status === "issued" || inv.status === "partially_paid" || inv.status === "overdue";

  return (
    <div className="space-y-6">
      <FinanceTabs />
      <Link href="/dashboard/invoices" className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">
        ← Invoices
      </Link>
      {notice && <Alert tone="success">{notice}</Alert>}

      <Card>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-2xl font-bold tracking-tight">Invoice {inv.invoice_number}</h1>
              <Badge tone={INVOICE_STATUS_TONES[inv.status]}>{INVOICE_STATUS_LABELS[inv.status]}</Badge>
            </div>
            <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
              Issued {formatDate(inv.issue_date)} · due {formatDate(inv.due_date)}
            </p>
          </div>
          <div className="text-right">
            <p className="text-sm text-zinc-500">Balance due</p>
            <p className="text-3xl font-bold tabular-nums">{formatMoney(inv.balance_due, inv.currency)}</p>
            {inv.pending_amount !== "0.00" && (
              <p className="text-sm text-amber-700 dark:text-amber-400">
                {formatMoney(inv.pending_amount, inv.currency)} pending verification (not yet paid)
              </p>
            )}
          </div>
        </div>
        {inv.status === "cancelled" && (
          <div className="mt-4">
            <Alert tone="info">
              Cancelled {formatDateTime(inv.cancelled_at)}{inv.cancellation_reason ? `: ${inv.cancellation_reason}` : ""}
            </Alert>
          </div>
        )}

        <div className="mt-6 grid gap-6 text-sm sm:grid-cols-2">
          <div>
            <p className="text-xs font-semibold tracking-wide text-zinc-500 uppercase">From</p>
            <p className="mt-1 font-medium">{inv.business_name}</p>
            {inv.business_address && <p className="whitespace-pre-line text-zinc-600 dark:text-zinc-400">{inv.business_address}</p>}
            {inv.tax_id && <p className="text-zinc-600 dark:text-zinc-400">{inv.tax_id_label}: {inv.tax_id}</p>}
          </div>
          <div>
            <p className="text-xs font-semibold tracking-wide text-zinc-500 uppercase">Bill to</p>
            <p className="mt-1 font-medium">
              <Link href={`/dashboard/members/${inv.member_id}`} className={linkClass}>{inv.member_name}</Link>{" "}
              <span className="font-mono text-xs text-zinc-500">{inv.member_code}</span>
            </p>
            {inv.member_email && <p className="text-zinc-600 dark:text-zinc-400">{inv.member_email}</p>}
            {inv.member_phone && <p className="text-zinc-600 dark:text-zinc-400">{inv.member_phone}</p>}
          </div>
        </div>
        <p className="mt-3 text-xs text-zinc-500">
          Names, addresses and tax details are as they were when the invoice was issued.
        </p>

        <div className="-mx-6 mt-6 overflow-x-auto">
          <table className="min-w-full divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
            <thead>
              <tr className="text-left text-xs font-semibold tracking-wide text-zinc-500 uppercase">
                <th scope="col" className="px-6 py-2">Description</th>
                <th scope="col" className="px-6 py-2 text-right">Qty</th>
                <th scope="col" className="px-6 py-2 text-right">Unit price</th>
                <th scope="col" className="px-6 py-2 text-right">Discount</th>
                <th scope="col" className="px-6 py-2 text-right">Amount</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
              {(inv.items ?? []).map((item, index) => (
                <tr key={index}>
                  <td className="px-6 py-2">{item.description}</td>
                  <td className="px-6 py-2 text-right tabular-nums">{item.quantity}</td>
                  <td className="px-6 py-2 text-right tabular-nums">{formatMoney(item.unit_price)}</td>
                  <td className="px-6 py-2 text-right tabular-nums">{item.discount === "0.00" ? "—" : `−${formatMoney(item.discount)}`}</td>
                  <td className="px-6 py-2 text-right tabular-nums">{formatMoney(item.line_total)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <dl className="mt-4 ml-auto max-w-xs space-y-1 text-sm">
          <Total label="Subtotal" value={formatMoney(inv.subtotal)} />
          {inv.discount_total !== "0.00" && <Total label="Discount" value={`−${formatMoney(inv.discount_total)}`} />}
          <Total label="Taxable amount" value={formatMoney(inv.taxable_amount)} />
          <Total label={`${inv.tax_label} (${inv.tax_rate}%)`} value={formatMoney(inv.tax_amount)} />
          <Total label="Total" value={formatMoney(inv.total, inv.currency)} strong />
          <Total label="Paid (net of refunds)" value={formatMoney(inv.amount_paid)} />
          <Total label="Balance due" value={formatMoney(inv.balance_due, inv.currency)} strong />
        </dl>
        {inv.notes && <p className="mt-4 text-sm whitespace-pre-wrap text-zinc-600 dark:text-zinc-400">Notes: {inv.notes}</p>}
      </Card>

      <Card title="Invoice PDF">
        <PdfActions label="invoice" filename={`${inv.invoice_number}.pdf`} load={() => api.invoices.pdf(gymId, inv.id)} />
      </Card>

      {open && can("payments:record") && (
        <Card title="Record a payment">
          {settings.error || gateways.error ? (
            <Alert tone="error">{settings.error ?? gateways.error}</Alert>
          ) : settings.data && gateways.data ? (
            <RecordPaymentForm key={`${inv.amount_paid}:${inv.pending_amount}`} gymId={gymId} invoice={inv}
              settings={settings.data} gateways={gateways.data} canRecord
              onRecorded={(payment) =>
                refresh(payment.status === "pending"
                  ? `Payment recorded as pending (${payment.reference ?? "awaiting verification"}).`
                  : `Payment recorded. Receipt ${payment.receipt_number ?? ""} issued.`)
              } />
          ) : (
            <FullPageSpinner label="Loading payment options…" />
          )}
        </Card>
      )}

      {can("payments:read") && (
        <Card title="Payments">
          {payments.error && <Alert tone="error">{payments.error}</Alert>}
          {payments.data && payments.data.length === 0 && <p className="text-sm text-zinc-500">No payments yet.</p>}
          {payments.data && payments.data.length > 0 && <PaymentsTable payments={payments.data} showMember={false} />}
        </Card>
      )}

      {can("invoices:manage") && inv.status !== "cancelled" && (
        <div className="grid gap-6 lg:grid-cols-2">
          <EditInvoice gymId={gymId} invoice={inv} onSaved={() => refresh("Invoice updated.")} />
          <CancelInvoice gymId={gymId} invoice={inv} onCancelled={() => refresh("Invoice cancelled.")} />
        </div>
      )}
    </div>
  );
}

function Total({ label, value, strong }: { label: string; value: ReactNode; strong?: boolean }) {
  return (
    <div className={strong ? "flex justify-between border-t border-zinc-200 pt-1 font-semibold dark:border-zinc-700" : "flex justify-between"}>
      <dt className="text-zinc-600 dark:text-zinc-400">{label}</dt>
      <dd className="tabular-nums">{value}</dd>
    </div>
  );
}

function EditInvoice({ gymId, invoice, onSaved }: { gymId: string; invoice: Invoice; onSaved: () => void }) {
  const [dueDate, setDueDate] = useState(invoice.due_date);
  const [notes, setNotes] = useState(invoice.notes ?? "");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setErrors({});
    try {
      await api.invoices.update(gymId, invoice.id, { due_date: dueDate, notes: notes.trim() || null });
      onSaved();
    } catch (err) {
      if (isApiError(err) && err.status === 422) setErrors(err.fieldErrors());
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Adjust invoice" description="Amounts never change after issue; due date and notes can be adjusted (audited).">
      <form onSubmit={submit} noValidate className="space-y-4">
        {error && <Alert tone="error">{error}</Alert>}
        <TextField label="Due date" name="due_date" type="date" value={dueDate} min={invoice.issue_date}
          onChange={(event) => setDueDate(event.target.value)} error={errors.due_date} />
        <TextAreaField label="Notes" name="invoice_notes" value={notes} maxLength={1000}
          onChange={(event) => setNotes(event.target.value)} error={errors.notes} />
        <Button type="submit" variant="secondary" loading={busy}>Save changes</Button>
      </form>
    </Card>
  );
}

function CancelInvoice({ gymId, invoice, onCancelled }: { gymId: string; invoice: Invoice; onCancelled: () => void }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const holdsMoney = invoice.amount_paid !== "0.00" || invoice.pending_amount !== "0.00";

  async function cancel() {
    const problem = validateReason(reason);
    if (problem) return setError(problem);
    setBusy(true);
    setError(null);
    try {
      await api.invoices.cancel(gymId, invoice.id, reason.trim());
      onCancelled();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Cancel invoice" description="The invoice is kept for your records with its number.">
      {holdsMoney ? (
        <p className="text-sm text-zinc-600 dark:text-zinc-400">
          This invoice has payments. Refund them (or resolve pending payments) before cancelling.
        </p>
      ) : (
        <div className="flex flex-wrap gap-2">
          <label className="min-w-48 flex-1">
            <span className="sr-only">Cancellation reason</span>
            <input value={reason} maxLength={300} onChange={(event) => setReason(event.target.value)}
              placeholder="Reason (required)" className={inputClass} />
          </label>
          <Button variant="danger" loading={busy} onClick={() => void cancel()}>Cancel invoice</Button>
        </div>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-red-600">{error}</p>}
    </Card>
  );
}
