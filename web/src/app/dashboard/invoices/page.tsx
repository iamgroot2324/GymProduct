"use client";

import {
  INVOICE_STATUS_LABELS,
  formatMoney,
  hasPermission,
  type InvoiceListParams,
  type InvoiceStatus,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useEffect, useState } from "react";

import { DateRangeFilter, rangeParams, type DateRangeValue } from "@/components/finance/DateRangeFilter";
import { PageHeader } from "@/components/finance/FinanceTabs";
import { Alert, Badge, Card, FullPageSpinner, Pagination } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { INVOICE_STATUS_TONES, buttonLinkClass, inputClass, linkClass, selectClass } from "@/lib/finance";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

const PAGE_SIZE = 20;

export default function InvoicesPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "invoices:read");
  const canRecord = hasPermission(activeMembership, "payments:record");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<InvoiceStatus | "">("");
  const [outstanding, setOutstanding] = useState(false);
  const [range, setRange] = useState<DateRangeValue>({ from: "", to: "" });
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    const timer = setTimeout(() => {
      setQ(search.trim());
      setOffset(0);
    }, 300);
    return () => clearTimeout(timer);
  }, [search]);

  const params: InvoiceListParams = {
    q: q || undefined,
    status: status || undefined,
    outstanding: outstanding || undefined,
    ...rangeParams(range),
    limit: PAGE_SIZE,
    offset,
  };
  const list = useApiData(canRead ? `invoices:${gymId}:${JSON.stringify(params)}` : null, () =>
    api.invoices.list(gymId, params),
  );

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to invoices.</Alert>;
  const filtered = Boolean(q || status || outstanding || range.from || range.to);

  return (
    <div className="space-y-6">
      <PageHeader title="Invoices" description="Invoices are created automatically when a membership plan is sold."
        actions={canRecord ? <Link href="/dashboard/payments/new" className={buttonLinkClass}>Record payment</Link> : undefined} />
      <Card>
        <div className="space-y-3">
          <div className="flex flex-wrap gap-3">
            <label className="min-w-56 flex-1">
              <span className="sr-only">Search invoices</span>
              <input type="search" value={search} onChange={(event) => setSearch(event.target.value)}
                placeholder="Search invoice number, member name or code…" className={inputClass} />
            </label>
            <label>
              <span className="sr-only">Status</span>
              <select value={status} className={selectClass}
                onChange={(event) => { setStatus(event.target.value as InvoiceStatus | ""); setOffset(0); }}>
                <option value="">All statuses</option>
                {Object.entries(INVOICE_STATUS_LABELS).filter(([value]) => value !== "draft")
                  .map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={outstanding} className="h-4 w-4 accent-emerald-600"
                onChange={(event) => { setOutstanding(event.target.checked); setOffset(0); }} />
              Outstanding only
            </label>
          </div>
          <DateRangeFilter value={range} onChange={(value) => { setRange(value); setOffset(0); }} presets={false} />
          <p className="text-xs text-zinc-500">Dates filter by issue date.</p>
        </div>

        <div className="mt-5">
          {list.error && <Alert tone="error">{list.error}</Alert>}
          {list.loading && !list.data ? (
            <FullPageSpinner label="Loading invoices…" />
          ) : list.data && list.data.items.length === 0 ? (
            <p className="py-10 text-center text-sm text-zinc-500">
              {filtered ? "No invoices match these filters." : "No invoices yet. Assign a plan to a member to create one."}
            </p>
          ) : (
            <div className="-mx-6 overflow-x-auto">
              <table className="min-w-full divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
                <thead>
                  <tr className="text-left text-xs font-semibold tracking-wide text-zinc-500 uppercase">
                    <th scope="col" className="px-6 py-2">Invoice</th>
                    <th scope="col" className="px-6 py-2">Member</th>
                    <th scope="col" className="px-6 py-2">Status</th>
                    <th scope="col" className="px-6 py-2 text-right">Total</th>
                    <th scope="col" className="px-6 py-2 text-right">Balance</th>
                    <th scope="col" className="px-6 py-2">Due</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                  {list.data?.items.map((inv) => (
                    <tr key={inv.id} className="hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
                      <td className="px-6 py-3">
                        <Link href={`/dashboard/invoices/${inv.id}`} className={linkClass}>{inv.invoice_number}</Link>
                        <p className="text-xs text-zinc-500">Issued {formatDate(inv.issue_date)}</p>
                      </td>
                      <td className="px-6 py-3">
                        <Link href={`/dashboard/members/${inv.member_id}`} className="hover:underline">{inv.member_name}</Link>
                        <p className="font-mono text-xs text-zinc-500">{inv.member_code}</p>
                      </td>
                      <td className="px-6 py-3">
                        <Badge tone={INVOICE_STATUS_TONES[inv.status]}>{INVOICE_STATUS_LABELS[inv.status]}</Badge>
                        {inv.pending_amount !== "0.00" && (
                          <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">{formatMoney(inv.pending_amount)} pending</p>
                        )}
                      </td>
                      <td className="px-6 py-3 text-right tabular-nums">{formatMoney(inv.total, inv.currency)}</td>
                      <td className="px-6 py-3 text-right tabular-nums">{formatMoney(inv.balance_due)}</td>
                      <td className="px-6 py-3 text-zinc-600 dark:text-zinc-400">{formatDate(inv.due_date)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
        {list.data && (
          <div className="mt-4">
            <Pagination total={list.data.total} limit={PAGE_SIZE} offset={offset} onChange={setOffset} />
          </div>
        )}
      </Card>
    </div>
  );
}
