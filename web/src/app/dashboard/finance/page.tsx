"use client";

import { PAYMENT_METHOD_LABELS, formatMoney, hasPermission, type PaymentMethod } from "@gymnexus/api-client";
import Link from "next/link";
import { useState } from "react";

import { DateRangeFilter, rangeParams, type DateRangeValue } from "@/components/finance/DateRangeFilter";
import { PageHeader } from "@/components/finance/FinanceTabs";
import { PaymentsTable } from "@/components/finance/PaymentsTable";
import { RevenueBars } from "@/components/finance/RevenueBars";
import { Alert, Card, FullPageSpinner, StatCard } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { linkClass, monthToDate } from "@/lib/finance";
import { useApiData } from "@/lib/use-api-data";

function spanDays(range: DateRangeValue): number {
  if (!range.from || !range.to) return 31;
  return (Date.parse(range.to) - Date.parse(range.from)) / 86_400_000 + 1;
}

export default function FinanceOverviewPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "finance:read");
  const canSeePayments = hasPermission(activeMembership, "payments:read");
  const [range, setRange] = useState<DateRangeValue>(() => monthToDate());
  const params = rangeParams(range);
  const granularity = spanDays(range) > 62 ? "month" : "day";

  const summary = useApiData(canRead ? `fin-summary:${gymId}:${JSON.stringify(params)}` : null, () =>
    api.finance.summary(gymId, params),
  );
  const series = useApiData(canRead ? `fin-series:${gymId}:${granularity}:${JSON.stringify(params)}` : null, () =>
    api.finance.revenue(gymId, { ...params, granularity }),
  );
  const recent = useApiData(canSeePayments ? `fin-recent:${gymId}` : null, () =>
    api.payments.list(gymId, { limit: 8 }),
  );

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to financial reports.</Alert>;
  const s = summary.data;
  const currency = s?.currency;

  return (
    <div className="space-y-6">
      <PageHeader title="Finance" description="Money actually collected, what is still owed, and what is awaiting verification." />

      <Card>
        <DateRangeFilter value={range} onChange={setRange} />
      </Card>

      {summary.error && <Alert tone="error">{summary.error}</Alert>}
      {!s && summary.loading ? (
        <FullPageSpinner label="Loading financial summary…" />
      ) : s ? (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard label="Collected today (net)" value={formatMoney(s.net_today, currency)} tone="green" />
            <StatCard label="This week (net)" value={formatMoney(s.net_this_week, currency)} tone="green" />
            <StatCard label="This month (net)" value={formatMoney(s.net_this_month, currency)} tone="green" />
            <StatCard label="Selected period (net)" value={formatMoney(s.collected_net, currency)}
              hint={`${formatMoney(s.collected_gross)} received − ${formatMoney(s.refunded)} refunded · ${s.successful_transactions} payment(s)`} />
            <StatCard label="Outstanding" value={formatMoney(s.outstanding, currency)} tone="amber"
              hint="Unpaid balances of open invoices, as of now" />
            <StatCard label="Overdue" value={formatMoney(s.overdue, currency)} tone="red" hint="Past the due date" />
            <StatCard label="Pending bank transfers" value={s.pending_bank_transfers}
              hint={`${formatMoney(s.pending_bank_transfer_amount, currency)} awaiting verification — not revenue`} />
            <StatCard label="Refunds in period" value={formatMoney(s.refunded, currency)}
              hint={s.pending_online_payments > 0 ? `${s.pending_online_payments} online payment(s) awaiting provider confirmation — not revenue` : undefined} />
          </div>
          {s.pending_bank_transfers > 0 && (
            <Alert tone="info">
              {s.pending_bank_transfers} bank transfer(s) need verification.{" "}
              <Link href="/dashboard/payments/pending" className="font-semibold underline">Review pending transfers</Link>
            </Alert>
          )}

          <div className="grid gap-6 lg:grid-cols-3">
            <Card title={`Net collections per ${granularity}`} className="lg:col-span-2"
              actions={<Link href="/dashboard/finance/reports" className={linkClass}>Full report →</Link>}>
              {series.error && <Alert tone="error">{series.error}</Alert>}
              {series.data ? (
                <RevenueBars points={series.data} granularity={granularity} currency={currency} />
              ) : (
                series.loading && <FullPageSpinner label="Loading chart…" />
              )}
            </Card>
            <Card title="By payment method" description="Completed payments in the period">
              {s.methods.length === 0 ? (
                <p className="text-sm text-zinc-500">No payments collected in this period.</p>
              ) : (
                <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
                  {s.methods.map((m) => (
                    <li key={`${m.method}:${m.label ?? ""}`} className="flex items-center justify-between gap-3 py-2">
                      <span>
                        {m.label ?? PAYMENT_METHOD_LABELS[m.method as PaymentMethod] ?? m.method}
                        <span className="ml-1 text-xs text-zinc-500">({m.count})</span>
                      </span>
                      <span className="text-right tabular-nums">
                        {formatMoney(m.net, currency)}
                        {m.net !== m.gross && <span className="block text-xs text-zinc-500">gross {formatMoney(m.gross)}</span>}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>

          <div className="grid gap-6 lg:grid-cols-3">
            {canSeePayments && (
              <Card title="Recent transactions" className="lg:col-span-2"
                actions={<Link href="/dashboard/payments" className={linkClass}>All payments →</Link>}>
                {recent.error && <Alert tone="error">{recent.error}</Alert>}
                {recent.data && recent.data.items.length === 0 && <p className="text-sm text-zinc-500">No payments yet.</p>}
                {recent.data && recent.data.items.length > 0 && <PaymentsTable payments={recent.data.items} />}
              </Card>
            )}
            <Card title="Top plans" description="Net collected per plan in the period">
              {s.top_plans.length === 0 ? (
                <p className="text-sm text-zinc-500">No plan payments in this period.</p>
              ) : (
                <ol className="space-y-2 text-sm">
                  {s.top_plans.map((plan, index) => (
                    <li key={plan.plan_name} className="flex justify-between gap-3">
                      <span>
                        <span className="mr-2 text-zinc-400">{index + 1}.</span>
                        {plan.plan_name}
                        <span className="ml-1 text-xs text-zinc-500">({plan.payments})</span>
                      </span>
                      <span className="tabular-nums">{formatMoney(plan.net, currency)}</span>
                    </li>
                  ))}
                </ol>
              )}
            </Card>
          </div>
          <p className="text-xs text-zinc-500">
            Revenue counts only completed payments, net of refunds. Pending bank transfers and unconfirmed online
            payments are never counted until verified. Invoiced in period: {formatMoney(s.invoiced, currency)}.
          </p>
        </>
      ) : null}
    </div>
  );
}
