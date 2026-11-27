"use client";

import { daysAgo, monthToDate } from "@/lib/finance";

export interface DateRangeValue {
  from: string;
  to: string;
}

const dateInput =
  "rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900";

/** Two date inputs plus quick presets. Empty values mean "no bound". */
export function DateRangeFilter({ value, onChange, presets = true }: {
  value: DateRangeValue;
  onChange: (value: DateRangeValue) => void;
  presets?: boolean;
}) {
  const today = daysAgo(0);
  const invalid = Boolean(value.from && value.to && value.to < value.from);
  return (
    <div className="flex flex-wrap items-center gap-2">
      <label className="flex items-center gap-2 text-sm">
        <span className="text-zinc-600 dark:text-zinc-400">From</span>
        <input type="date" value={value.from} max={value.to || undefined} className={dateInput}
          aria-invalid={invalid || undefined}
          onChange={(event) => onChange({ ...value, from: event.target.value })} />
      </label>
      <label className="flex items-center gap-2 text-sm">
        <span className="text-zinc-600 dark:text-zinc-400">To</span>
        <input type="date" value={value.to} min={value.from || undefined} className={dateInput}
          aria-invalid={invalid || undefined}
          onChange={(event) => onChange({ ...value, to: event.target.value })} />
      </label>
      {presets && (
        <div className="flex flex-wrap gap-1">
          <Preset label="Today" onClick={() => onChange({ from: today, to: today })} />
          <Preset label="7 days" onClick={() => onChange({ from: daysAgo(6), to: today })} />
          <Preset label="This month" onClick={() => onChange(monthToDate())} />
          <Preset label="30 days" onClick={() => onChange({ from: daysAgo(29), to: today })} />
          <Preset label="Clear" onClick={() => onChange({ from: "", to: "" })} />
        </div>
      )}
      {invalid && <p role="alert" className="w-full text-sm text-red-600">The end date must be on or after the start date.</p>}
    </div>
  );
}

function Preset({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick}
      className="rounded-md px-2.5 py-1.5 text-xs font-medium text-zinc-700 ring-1 ring-zinc-200 hover:bg-zinc-100 dark:text-zinc-300 dark:ring-zinc-700 dark:hover:bg-zinc-800">
      {label}
    </button>
  );
}

/** Convert to API query params, dropping empty or inverted ranges. */
export function rangeParams(value: DateRangeValue): { date_from?: string; date_to?: string } {
  if (value.from && value.to && value.to < value.from) return {};
  return { date_from: value.from || undefined, date_to: value.to || undefined };
}
