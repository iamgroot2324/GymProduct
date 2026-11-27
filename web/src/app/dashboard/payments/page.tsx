"use client";

import {
  PAYMENT_METHOD_LABELS,
  PAYMENT_STATUS_LABELS,
  hasPermission,
  type PaymentListParams,
  type PaymentMethod,
  type PaymentRecordStatus,
} from "@gymnexus/api-client";
import { useEffect, useState } from "react";

import { DateRangeFilter, rangeParams, type DateRangeValue } from "@/components/finance/DateRangeFilter";
import { PageHeader } from "@/components/finance/FinanceTabs";
import { PaymentsTable } from "@/components/finance/PaymentsTable";
import { Alert, Card, FullPageSpinner, Pagination } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { inputClass, selectClass } from "@/lib/finance";
import { useApiData } from "@/lib/use-api-data";

const PAGE_SIZE = 20;

export default function PaymentsPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "payments:read");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<PaymentRecordStatus | "">("");
  const [method, setMethod] = useState<PaymentMethod | "">("");
  const [range, setRange] = useState<DateRangeValue>({ from: "", to: "" });
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    const timer = setTimeout(() => {
      setQ(search.trim());
      setOffset(0);
    }, 300);
    return () => clearTimeout(timer);
  }, [search]);

  const params: PaymentListParams = {
    q: q || undefined,
    status: status || undefined,
    method: method || undefined,
    ...rangeParams(range),
    limit: PAGE_SIZE,
    offset,
  };
  const list = useApiData(canRead ? `payments:${gymId}:${JSON.stringify(params)}` : null, () =>
    api.payments.list(gymId, params),
  );

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to payments.</Alert>;
  const filtered = Boolean(q || status || method || range.from || range.to);

  return (
    <div className="space-y-6">
      <PageHeader title="Payments"
        description="Every payment recorded at this gym. Record new payments from an invoice." />
      <Card>
        <div className="space-y-3">
          <div className="flex flex-wrap gap-3">
            <label className="min-w-56 flex-1">
              <span className="sr-only">Search payments</span>
              <input type="search" value={search} onChange={(event) => setSearch(event.target.value)}
                placeholder="Search member, reference, receipt or invoice number…" className={inputClass} />
            </label>
            <label>
              <span className="sr-only">Status</span>
              <select value={status} className={selectClass}
                onChange={(event) => { setStatus(event.target.value as PaymentRecordStatus | ""); setOffset(0); }}>
                <option value="">All statuses</option>
                {Object.entries(PAYMENT_STATUS_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label>
              <span className="sr-only">Method</span>
              <select value={method} className={selectClass}
                onChange={(event) => { setMethod(event.target.value as PaymentMethod | ""); setOffset(0); }}>
                <option value="">All methods</option>
                {Object.entries(PAYMENT_METHOD_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
          </div>
          <DateRangeFilter value={range} onChange={(value) => { setRange(value); setOffset(0); }} />
        </div>

        <div className="mt-5">
          {list.error && <Alert tone="error">{list.error}</Alert>}
          {list.loading && !list.data ? (
            <FullPageSpinner label="Loading payments…" />
          ) : list.data && list.data.items.length === 0 ? (
            <p className="py-10 text-center text-sm text-zinc-500">
              {filtered ? "No payments match these filters." : "No payments recorded yet."}
            </p>
          ) : (
            list.data && <PaymentsTable payments={list.data.items} />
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
