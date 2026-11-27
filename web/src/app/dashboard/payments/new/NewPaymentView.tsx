"use client";

import { INVOICE_STATUS_LABELS, formatMoney, hasPermission } from "@gymnexus/api-client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { PageHeader } from "@/components/finance/FinanceTabs";
import { RecordPaymentForm } from "@/components/finance/RecordPaymentForm";
import { Alert, Badge, Card, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { INVOICE_STATUS_TONES, inputClass, linkClass } from "@/lib/finance";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

export function NewPaymentView() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const invoiceId = searchParams.get("invoice");
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRecord = hasPermission(activeMembership, "payments:record");
  const canReadInvoices = hasPermission(activeMembership, "invoices:read");

  const invoice = useApiData(invoiceId && canRecord ? `invoice:${gymId}:${invoiceId}` : null, () =>
    api.invoices.get(gymId, invoiceId ?? ""),
  );
  const settings = useApiData(canRecord ? `billing:${gymId}` : null, () => api.finance.settings(gymId));
  const gateways = useApiData(canRecord ? `gateways:${gymId}` : null, () => api.finance.gateways(gymId));

  if (!activeMembership) return null;
  if (!canRecord) return <Alert tone="warning">Your role cannot record payments.</Alert>;

  return (
    <div className="space-y-6">
      <PageHeader title="Record a payment" description="Payments are always recorded against an invoice." />
      {!invoiceId ? (
        canReadInvoices ? (
          <InvoicePicker gymId={gymId} onPick={(id) => router.push(`/dashboard/payments/new?invoice=${id}`)} />
        ) : (
          <Alert tone="info">Open a member&apos;s invoice to record a payment.</Alert>
        )
      ) : invoice.error || settings.error || gateways.error ? (
        <Alert tone="error">{invoice.error ?? settings.error ?? gateways.error}</Alert>
      ) : !invoice.data || !settings.data || !gateways.data ? (
        <FullPageSpinner label="Loading invoice…" />
      ) : (
        <Card title={`Invoice ${invoice.data.invoice_number}`}
          description={`${invoice.data.member_name} (${invoice.data.member_code}) · total ${formatMoney(invoice.data.total, invoice.data.currency)} · balance ${formatMoney(invoice.data.balance_due, invoice.data.currency)}`}
          actions={<Link href={`/dashboard/invoices/${invoice.data.id}`} className={linkClass}>Open invoice</Link>}>
          <RecordPaymentForm gymId={gymId} invoice={invoice.data} settings={settings.data} gateways={gateways.data}
            canRecord={canRecord} onRecorded={(payment) => router.push(`/dashboard/payments/${payment.id}`)} />
        </Card>
      )}
    </div>
  );
}

function InvoicePicker({ gymId, onPick }: { gymId: string; onPick: (id: string) => void }) {
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setQ(search.trim()), 300);
    return () => clearTimeout(timer);
  }, [search]);
  const list = useApiData(`invoice-picker:${gymId}:${q}`, () =>
    api.invoices.list(gymId, { outstanding: true, q: q || undefined, limit: 10 }),
  );
  return (
    <Card title="Choose an invoice" description="Showing invoices with an outstanding balance.">
      <label className="block">
        <span className="sr-only">Search invoices</span>
        <input type="search" value={search} onChange={(event) => setSearch(event.target.value)}
          placeholder="Search member name, code or invoice number…" className={inputClass} />
      </label>
      <div className="mt-4">
        {list.error && <Alert tone="error">{list.error}</Alert>}
        {list.loading && !list.data && <FullPageSpinner label="Loading invoices…" />}
        {list.data && list.data.items.length === 0 && (
          <p className="py-6 text-center text-sm text-zinc-500">No outstanding invoices found.</p>
        )}
        <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
          {list.data?.items.map((inv) => (
            <li key={inv.id}>
              <button type="button" onClick={() => onPick(inv.id)}
                className="flex w-full flex-wrap items-center justify-between gap-3 py-3 text-left text-sm hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
                <span>
                  <span className="font-medium">{inv.invoice_number}</span> · {inv.member_name}
                  <span className="ml-2"><Badge tone={INVOICE_STATUS_TONES[inv.status]}>{INVOICE_STATUS_LABELS[inv.status]}</Badge></span>
                  <span className="block text-xs text-zinc-500">Due {formatDate(inv.due_date)}</span>
                </span>
                <span className="tabular-nums">{formatMoney(inv.balance_due, inv.currency)} due</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </Card>
  );
}
