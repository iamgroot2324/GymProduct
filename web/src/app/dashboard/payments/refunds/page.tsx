"use client";

import { hasPermission } from "@gymnexus/api-client";
import { useState } from "react";

import { DateRangeFilter, rangeParams, type DateRangeValue } from "@/components/finance/DateRangeFilter";
import { PageHeader } from "@/components/finance/FinanceTabs";
import { PaymentsTable } from "@/components/finance/PaymentsTable";
import { Alert, Card, FullPageSpinner, Pagination, cx } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

const PAGE_SIZE = 20;
const VIEWS = [
  { status: "partially_refunded", label: "Partially refunded" },
  { status: "refunded", label: "Fully refunded" },
] as const;

export default function RefundsPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "payments:read");
  const canRefund = hasPermission(activeMembership, "payments:refund");
  const [view, setView] = useState<(typeof VIEWS)[number]["status"]>("partially_refunded");
  const [range, setRange] = useState<DateRangeValue>({ from: "", to: "" });
  const [offset, setOffset] = useState(0);
  const params = { status: view, ...rangeParams(range), limit: PAGE_SIZE, offset };
  const list = useApiData(canRead ? `refunds:${gymId}:${JSON.stringify(params)}` : null, () =>
    api.payments.list(gymId, params),
  );

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to payments.</Alert>;

  return (
    <div className="space-y-6">
      <PageHeader title="Refunds"
        description="Payments that were partly or fully returned. Refund records are permanent and audited." />
      <Alert tone="info">
        {canRefund
          ? "To refund money, open the payment and use “Refund”. eSewa and Khalti refunds must also be made in the provider's merchant dashboard."
          : "Only owners and managers can issue refunds."}
      </Alert>
      <Card>
        <div className="flex flex-wrap items-center gap-3">
          <div role="tablist" aria-label="Refund status" className="flex gap-1">
            {VIEWS.map((v) => (
              <button key={v.status} type="button" role="tab" aria-selected={view === v.status}
                onClick={() => { setView(v.status); setOffset(0); }}
                className={cx("rounded-md px-3 py-1.5 text-sm font-medium",
                  view === v.status ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900" : "text-zinc-600 hover:bg-zinc-100 dark:text-zinc-400 dark:hover:bg-zinc-800")}>
                {v.label}
              </button>
            ))}
          </div>
          <DateRangeFilter value={range} onChange={(value) => { setRange(value); setOffset(0); }} presets={false} />
        </div>
        <div className="mt-5">
          {list.error && <Alert tone="error">{list.error}</Alert>}
          {list.loading && !list.data ? (
            <FullPageSpinner label="Loading refunds…" />
          ) : list.data && list.data.items.length === 0 ? (
            <p className="py-10 text-center text-sm text-zinc-500">No refunded payments here.</p>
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
