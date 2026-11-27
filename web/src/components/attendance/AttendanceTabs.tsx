"use client";

import { hasPermission, type Permission } from "@gymnexus/api-client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { cx } from "@/components/ui";
import { useAuth } from "@/lib/auth/AuthProvider";

const TABS: ReadonlyArray<{ href: string; label: string; permission: Permission; exact?: boolean }> = [
  { href: "/dashboard/attendance", label: "Today", permission: "attendance:read", exact: true },
  { href: "/dashboard/attendance/scan", label: "Scan & check in", permission: "attendance:check_in" },
  { href: "/dashboard/attendance/history", label: "History", permission: "attendance:read" },
  { href: "/dashboard/attendance/reports", label: "Analytics", permission: "attendance:reports" },
];

export function AttendanceTabs() {
  const { activeMembership } = useAuth();
  const pathname = usePathname();
  return (
    <nav aria-label="Attendance" className="-mx-1 flex gap-1 overflow-x-auto pb-1">
      {TABS.filter((tab) => hasPermission(activeMembership, tab.permission)).map((tab) => {
        const active = tab.exact ? pathname === tab.href : pathname === tab.href || pathname.startsWith(`${tab.href}/`);
        const record = tab.href === "/dashboard/attendance/history" && /^\/dashboard\/attendance\/[0-9a-f-]{36}$/.test(pathname);
        return (
          <Link key={tab.href} href={tab.href} aria-current={active || record ? "page" : undefined}
            className={cx(
              "rounded-full px-3 py-1.5 text-sm font-medium whitespace-nowrap",
              active || record
                ? "bg-emerald-600 text-white"
                : "bg-white text-zinc-700 ring-1 ring-zinc-200 hover:bg-zinc-100 dark:bg-zinc-900 dark:text-zinc-300 dark:ring-zinc-800 dark:hover:bg-zinc-800",
            )}>
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}

export function AttendanceHeader({ title, description, actions }: {
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return (
    <div className="space-y-4">
      <AttendanceTabs />
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">{title}</h1>
          {description && <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">{description}</p>}
        </div>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </div>
    </div>
  );
}

/** Simple accessible bar chart for visit counts (pure CSS). */
export function VisitBars({ points, label, height = "h-40" }: {
  points: { key: string; label: string; value: number }[];
  label: string;
  height?: string;
}) {
  const max = points.reduce((a, p) => Math.max(a, p.value), 0);
  if (points.length === 0) return <p className="py-8 text-center text-sm text-zinc-500">No data for this period.</p>;
  if (max === 0) return <p className="py-8 text-center text-sm text-zinc-500">No visits in this period.</p>;
  return (
    <figure>
      <div role="img" aria-label={label} className={cx("flex items-end gap-0.5 border-b border-zinc-200 dark:border-zinc-800", height)}>
        {points.map((p) => (
          <div key={p.key} className="group flex h-full flex-1 items-end" title={`${p.label}: ${p.value} visit(s)`}>
            <div className="w-full rounded-t bg-emerald-500 group-hover:bg-emerald-600 dark:bg-emerald-600"
              style={{ height: `${p.value > 0 ? Math.max((p.value / max) * 100, 2) : 0}%` }} />
          </div>
        ))}
      </div>
      <figcaption className="mt-2 flex justify-between text-xs text-zinc-500">
        <span>{points[0]?.label}</span>
        <span>Highest: {max}</span>
        <span>{points[points.length - 1]?.label}</span>
      </figcaption>
    </figure>
  );
}
