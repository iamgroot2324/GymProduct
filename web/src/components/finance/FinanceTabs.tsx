"use client";

import { hasPermission, type Permission } from "@gymnexus/api-client";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { cx } from "@/components/ui";
import { useAuth } from "@/lib/auth/AuthProvider";

const TABS: ReadonlyArray<{ href: string; label: string; permission: Permission; exact?: boolean }> = [
  { href: "/dashboard/finance", label: "Overview", permission: "finance:read", exact: true },
  { href: "/dashboard/finance/reports", label: "Reports", permission: "finance:read" },
  { href: "/dashboard/invoices", label: "Invoices", permission: "invoices:read" },
  { href: "/dashboard/payments", label: "Payments", permission: "payments:read", exact: true },
  { href: "/dashboard/payments/pending", label: "Pending transfers", permission: "payments:read" },
  { href: "/dashboard/payments/refunds", label: "Refunds", permission: "payments:read" },
  { href: "/dashboard/finance/gateways", label: "Payment methods", permission: "finance:settings" },
  { href: "/dashboard/finance/settings", label: "Tax & invoices", permission: "finance:settings" },
];

/** Secondary navigation shared by every finance page. */
export function FinanceTabs() {
  const { activeMembership } = useAuth();
  const pathname = usePathname();
  const tabs = TABS.filter((tab) => hasPermission(activeMembership, tab.permission));
  return (
    <nav aria-label="Finance" className="-mx-1 flex gap-1 overflow-x-auto pb-1">
      {tabs.map((tab) => {
        const active = tab.exact
          ? pathname === tab.href
          : pathname === tab.href || pathname.startsWith(`${tab.href}/`);
        // Payments detail pages belong to the payments tab.
        const paymentsDetail =
          tab.href === "/dashboard/payments" &&
          pathname.startsWith("/dashboard/payments/") &&
          !["/dashboard/payments/pending", "/dashboard/payments/refunds"].includes(pathname);
        return (
          <Link
            key={tab.href}
            href={tab.href}
            aria-current={active || paymentsDetail ? "page" : undefined}
            className={cx(
              "rounded-full px-3 py-1.5 text-sm font-medium whitespace-nowrap",
              active || paymentsDetail
                ? "bg-emerald-600 text-white"
                : "bg-white text-zinc-700 ring-1 ring-zinc-200 hover:bg-zinc-100 dark:bg-zinc-900 dark:text-zinc-300 dark:ring-zinc-800 dark:hover:bg-zinc-800",
            )}
          >
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}

export function PageHeader({ title, description, actions }: {
  title: string;
  description?: string;
  actions?: React.ReactNode;
}) {
  return (
    <div className="space-y-4">
      <FinanceTabs />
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
