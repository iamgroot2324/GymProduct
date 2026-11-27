"use client";

import {
  PAYMENT_METHOD_LABELS,
  PAYMENT_STATUS_LABELS,
  formatMoney,
  type Payment,
} from "@gymnexus/api-client";
import Link from "next/link";
import type { ReactNode } from "react";

import { Badge } from "@/components/ui";
import { PAYMENT_STATUS_TONES, formatDateTime, linkClass } from "@/lib/finance";

/** Payments table used by the payments, pending, refunds and invoice pages. */
export function PaymentsTable({ payments, showMember = true, actions }: {
  payments: Payment[];
  showMember?: boolean;
  actions?: (payment: Payment) => ReactNode;
}) {
  return (
    <div className="-mx-6 overflow-x-auto">
      <table className="min-w-full divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
        <thead>
          <tr className="text-left text-xs font-semibold tracking-wide text-zinc-500 uppercase">
            <th scope="col" className="px-6 py-2">Payment</th>
            {showMember && <th scope="col" className="px-6 py-2">Member</th>}
            <th scope="col" className="px-6 py-2">Method</th>
            <th scope="col" className="px-6 py-2">Status</th>
            <th scope="col" className="px-6 py-2 text-right">Amount</th>
            <th scope="col" className="px-6 py-2">Date</th>
            {actions && <th scope="col" className="px-6 py-2"><span className="sr-only">Actions</span></th>}
          </tr>
        </thead>
        <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
          {payments.map((p) => (
            <tr key={p.id} className="align-top hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
              <td className="px-6 py-3">
                <Link href={`/dashboard/payments/${p.id}`} className={linkClass}>
                  {p.receipt_number ?? "View payment"}
                </Link>
                <p className="text-xs text-zinc-500">
                  Invoice{" "}
                  <Link href={`/dashboard/invoices/${p.invoice_id}`} className="hover:underline">
                    {p.invoice_number}
                  </Link>
                </p>
              </td>
              {showMember && (
                <td className="px-6 py-3">
                  <Link href={`/dashboard/members/${p.member.id}`} className="hover:underline">
                    {p.member.full_name}
                  </Link>
                  <p className="font-mono text-xs text-zinc-500">{p.member.member_code}</p>
                </td>
              )}
              <td className="px-6 py-3">
                {p.method === "other" && p.method_label ? p.method_label : PAYMENT_METHOD_LABELS[p.method]}
                {p.reference && <p className="font-mono text-xs text-zinc-500">{p.reference}</p>}
              </td>
              <td className="px-6 py-3">
                <Badge tone={PAYMENT_STATUS_TONES[p.status]}>{PAYMENT_STATUS_LABELS[p.status]}</Badge>
                {p.failure_reason && p.status !== "completed" && (
                  <p className="mt-1 max-w-56 text-xs text-zinc-500">{p.failure_reason}</p>
                )}
              </td>
              <td className="px-6 py-3 text-right tabular-nums">
                {formatMoney(p.amount, p.currency)}
                {p.refunded_amount !== "0.00" && (
                  <p className="text-xs text-sky-700 dark:text-sky-400">−{formatMoney(p.refunded_amount)} refunded</p>
                )}
              </td>
              <td className="px-6 py-3 text-zinc-600 dark:text-zinc-400">{formatDateTime(p.paid_at ?? p.created_at)}</td>
              {actions && <td className="px-6 py-3">{actions(p)}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
