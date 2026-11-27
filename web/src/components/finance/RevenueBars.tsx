import { formatMoney, type RevenuePoint } from "@gymnexus/api-client";

import { formatDate } from "@/lib/format";
import { fromCents, toCents } from "@/lib/finance";

/**
 * Accessible bar chart of net collections (pure CSS, no chart library). Bar heights are a
 * visual approximation only; exact figures are in the title text and the table view.
 */
export function RevenueBars({ points, granularity = "day", currency }: {
  points: RevenuePoint[];
  granularity?: "day" | "month";
  currency?: string;
}) {
  const values = points.map((p) => toCents(p.net));
  const max = values.reduce((a, b) => (b > a ? b : a), BigInt(0));
  const label = (period: string) =>
    granularity === "month"
      ? new Date(Number(period.slice(0, 4)), Number(period.slice(5, 7)) - 1, 1).toLocaleDateString(undefined, {
          month: "short",
          year: "2-digit",
        })
      : formatDate(period);
  if (points.length === 0) return <p className="py-8 text-center text-sm text-zinc-500">No data for this period.</p>;
  if (max <= BigInt(0)) {
    return <p className="py-8 text-center text-sm text-zinc-500">No money was collected in this period.</p>;
  }
  return (
    <figure>
      <div role="img" aria-label={`Net collections per ${granularity}`}
        className="flex h-48 items-end gap-0.5 border-b border-zinc-200 dark:border-zinc-800">
        {points.map((point, index) => {
          const value = values[index] ?? BigInt(0);
          // Percent with 0.1 precision, computed on integers.
          const pct = value <= BigInt(0) ? 0 : Number((value * BigInt(1000)) / max) / 10;
          return (
            <div key={point.period} className="group relative flex h-full flex-1 items-end"
              title={`${label(point.period)}: ${formatMoney(point.net, currency)} net, ${point.transactions} payment(s)`}>
              <div className="w-full rounded-t bg-emerald-500 group-hover:bg-emerald-600 dark:bg-emerald-600"
                style={{ height: `${Math.max(pct, value > BigInt(0) ? 1.5 : 0)}%` }} />
            </div>
          );
        })}
      </div>
      <figcaption className="mt-2 flex justify-between text-xs text-zinc-500">
        <span>{label(points[0]?.period ?? "")}</span>
        <span>Highest: {formatMoney(fromCents(max), currency)}</span>
        <span>{label(points[points.length - 1]?.period ?? "")}</span>
      </figcaption>
    </figure>
  );
}

