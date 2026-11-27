"use client";

import {
  describeError,
  formatMoney,
  hasPermission,
  INVOICE_STATUS_LABELS,
  type NotificationPreference,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useState } from "react";

import { PaymentsTable } from "@/components/finance/PaymentsTable";
import { Alert, Badge, Card } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { INVOICE_STATUS_TONES, formatDateTime, linkClass } from "@/lib/finance";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

/** Invoices, payments and reminder consent on a member's page. */
export function MemberBilling({ gymId, memberId, hasEmail }: { gymId: string; memberId: string; hasEmail: boolean }) {
  const { activeMembership } = useAuth();
  const can = (p: Parameters<typeof hasPermission>[1]) => hasPermission(activeMembership, p);
  const invoices = useApiData(can("invoices:read") ? `member-invoices:${gymId}:${memberId}` : null, () =>
    api.invoices.list(gymId, { member_id: memberId, limit: 20 }),
  );
  const payments = useApiData(can("payments:read") ? `member-payments:${gymId}:${memberId}` : null, () =>
    api.payments.list(gymId, { member_id: memberId, limit: 20 }),
  );
  const prefs = useApiData(`member-prefs:${gymId}:${memberId}`, () => api.notifications.preferences(gymId, memberId));

  return (
    <>
      {can("invoices:read") && (
        <Card title="Invoices">
          {invoices.error && <Alert tone="error">{invoices.error}</Alert>}
          {invoices.data && invoices.data.items.length === 0 && <p className="text-sm text-zinc-500">No invoices yet.</p>}
          {invoices.data && invoices.data.items.length > 0 && (
            <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
              {invoices.data.items.map((inv) => (
                <li key={inv.id} className="flex flex-wrap items-center justify-between gap-3 py-3 text-sm">
                  <div>
                    <Link href={`/dashboard/invoices/${inv.id}`} className={linkClass}>{inv.invoice_number}</Link>
                    <span className="ml-2 text-zinc-500">issued {formatDate(inv.issue_date)}, due {formatDate(inv.due_date)}</span>
                  </div>
                  <div className="flex flex-wrap items-center gap-3">
                    <Badge tone={INVOICE_STATUS_TONES[inv.status]}>{INVOICE_STATUS_LABELS[inv.status]}</Badge>
                    <span>Total {formatMoney(inv.total, inv.currency)}</span>
                    <span className="font-semibold">Balance {formatMoney(inv.balance_due, inv.currency)}</span>
                    {inv.pending_amount !== "0.00" && (
                      <span className="text-amber-700 dark:text-amber-400">
                        {formatMoney(inv.pending_amount, inv.currency)} awaiting verification
                      </span>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
      {can("payments:read") && (
        <Card title="Payments">
          {payments.error && <Alert tone="error">{payments.error}</Alert>}
          {payments.data && payments.data.items.length === 0 && <p className="text-sm text-zinc-500">No payments yet.</p>}
          {payments.data && payments.data.items.length > 0 && <PaymentsTable payments={payments.data.items} showMember={false} />}
        </Card>
      )}
      {prefs.data && (
        <ConsentCard key={prefs.data.consent_recorded_at ?? "none"} gymId={gymId} memberId={memberId} hasEmail={hasEmail}
          initial={prefs.data} canEdit={can("members:update")} onSaved={prefs.reload} />
      )}
      {prefs.error && <Alert tone="error">{prefs.error}</Alert>}
    </>
  );
}

function ConsentCard({ gymId, memberId, hasEmail, initial, canEdit, onSaved }: {
  gymId: string;
  memberId: string;
  hasEmail: boolean;
  initial: NotificationPreference;
  canEdit: boolean;
  onSaved: () => void;
}) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function toggle(value: boolean) {
    setSaving(true);
    setError(null);
    try {
      await api.notifications.setPreferences(gymId, memberId, value);
      onSaved();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="Email reminders"
      description="Record the member's consent before sending reminder emails (expiry, due and overdue invoices).">
      {error && <Alert tone="error">{error}</Alert>}
      <label className="flex items-center gap-3 text-sm">
        <input type="checkbox" className="h-4 w-4" checked={initial.email_reminders}
          disabled={!canEdit || saving} onChange={(e) => toggle(e.target.checked)} />
        The member agreed to receive reminder emails
      </label>
      {initial.consent_recorded_at && (
        <p className="mt-2 text-xs text-zinc-500">Last changed {formatDateTime(initial.consent_recorded_at)}</p>
      )}
      {initial.email_reminders && !hasEmail && (
        <p className="mt-2 text-xs text-amber-700 dark:text-amber-400">This member has no email address, so no emails will be sent.</p>
      )}
    </Card>
  );
}
