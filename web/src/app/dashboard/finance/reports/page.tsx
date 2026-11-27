"use client";

import { describeError, formatMoney, hasPermission } from "@gymnexus/api-client";
import { useState } from "react";

import { DateRangeFilter, rangeParams, type DateRangeValue } from "@/components/finance/DateRangeFilter";
import { PageHeader } from "@/components/finance/FinanceTabs";
import { RevenueBars } from "@/components/finance/RevenueBars";
import { Alert, Button, Card, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { daysAgo, fromCents, saveBlob, selectClass, toCents } from "@/lib/finance";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

export default function FinanceReportsPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "finance:read");
  const [range, setRange] = useState<DateRangeValue>(() => ({ from: daysAgo(29), to: daysAgo(0) }));
  const [granularity, setGranularity] = useState<"day" | "month">("day");
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const params = rangeParams(range);

  const series = useApiData(canRead ? `fin-report:${gymId}:${granularity}:${JSON.stringify(params)}` : null, () =>
    api.finance.revenue(gymId, { ...params, granularity }),
  );
  const summary = useApiData(canRead ? `fin-report-summary:${gymId}:${JSON.stringify(params)}` : null, () =>
    api.finance.summary(gymId, params),
  );

  async function exportCsv() {
    setExporting(true);
    setExportError(null);
    try {
      const blob = await api.finance.exportCsv(gymId, params);
      saveBlob(blob, `payments_${params.date_from ?? "start"}_${params.date_to ?? "today"}.csv`);
    } catch (error) {
      setExportError(describeError(error));
    } finally {
      setExporting(false);
    }
  }

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to financial reports.</Alert>;
  const currency = summary.data?.currency;
  const points = series.data ?? [];
  const totals = points.reduce(
    (acc, p) => ({
      collected: acc.collected + toCents(p.collected),
      refunded: acc.refunded + toCents(p.refunded),
      net: acc.net + toCents(p.net),
      transactions: acc.transactions + p.transactions,
    }),
    { collected: BigInt(0), refunded: BigInt(0), net: BigInt(0), transactions: 0 },
  );

  return (
    <div className="space-y-6">
      <PageHeader title="Financial reports" description="Collections, refunds and net revenue over time."
        actions={<Button variant="secondary" loading={exporting} onClick={() => void exportCsv()}>Export payments CSV</Button>} />
      {exportError && <Alert tone="error">{exportError}</Alert>}

      <Card>
        <div className="flex flex-wrap items-center gap-3">
          <DateRangeFilter value={range} onChange={setRange} />
          <label className="flex items-center gap-2 text-sm">
            <span className="text-zinc-600 dark:text-zinc-400">Group by</span>
            <select value={granularity} className={selectClass}
              onChange={(event) => setGranularity(event.target.value as "day" | "month")}>
              <option value="day">Day</option>
              <option value="month">Month</option>
            </select>
          </label>
        </div>
      </Card>

      {series.error && <Alert tone="error">{series.error}</Alert>}
      {!series.data && series.loading ? (
        <FullPageSpinner label="Loading report…" />
      ) : series.data ? (
        <>
          <Card title="Net collections">
            <RevenueBars points={points} granularity={granularity} currency={currency} />
          </Card>
          <Card title="Breakdown" description="Collected = completed payments by payment date; refunds by refund date.">
            {points.length === 0 ? (
              <p className="text-sm text-zinc-500">No data for this period.</p>
            ) : (
              <div className="-mx-6 overflow-x-auto">
                <table className="min-w-full divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
                  <thead>
                    <tr className="text-left text-xs font-semibold tracking-wide text-zinc-500 uppercase">
                      <th scope="col" className="px-6 py-2">{granularity === "day" ? "Date" : "Month"}</th>
                      <th scope="col" className="px-6 py-2 text-right">Payments</th>
                      <th scope="col" className="px-6 py-2 text-right">Collected</th>
                      <th scope="col" className="px-6 py-2 text-right">Refunded</th>
                      <th scope="col" className="px-6 py-2 text-right">Net</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                    {points.filter((p) => p.transactions > 0 || p.refunded !== "0.00").map((p) => (
                      <tr key={p.period}>
                        <td className="px-6 py-2">
                          {granularity === "day" ? formatDate(p.period) : p.period.slice(0, 7)}
                        </td>
                        <td className="px-6 py-2 text-right tabular-nums">{p.transactions}</td>
                        <td className="px-6 py-2 text-right tabular-nums">{formatMoney(p.collected)}</td>
                        <td className="px-6 py-2 text-right tabular-nums">{formatMoney(p.refunded)}</td>
                        <td className="px-6 py-2 text-right font-medium tabular-nums">{formatMoney(p.net)}</td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot>
                    <tr className="border-t-2 border-zinc-200 font-semibold dark:border-zinc-700">
                      <td className="px-6 py-2">Total</td>
                      <td className="px-6 py-2 text-right tabular-nums">{totals.transactions}</td>
                      <td className="px-6 py-2 text-right tabular-nums">{formatMoney(fromCents(totals.collected))}</td>
                      <td className="px-6 py-2 text-right tabular-nums">{formatMoney(fromCents(totals.refunded))}</td>
                      <td className="px-6 py-2 text-right tabular-nums">{formatMoney(fromCents(totals.net), currency)}</td>
                    </tr>
                  </tfoot>
                </table>
                {totals.transactions === 0 && totals.refunded === BigInt(0) && (
                  <p className="px-6 py-4 text-sm text-zinc-500">No payments or refunds in this period.</p>
                )}
              </div>
            )}
          </Card>
        </>
      ) : null}
    </div>
  );
}
