"use client";

import { describeError, hasPermission, type AppNotification } from "@gymnexus/api-client";
import Link from "next/link";
import { useState } from "react";

import { Alert, Badge, Button, Card, FullPageSpinner, Pagination } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDateTime, linkClass, selectClass } from "@/lib/finance";
import { useApiData } from "@/lib/use-api-data";

const PAGE_SIZE = 20;

const KIND_LABELS: Record<string, string> = {
  membership_expiring: "Membership expiring",
  membership_expired: "Membership expired",
  invoice_due_soon: "Payment due soon",
  invoice_overdue: "Invoice overdue",
  payment_failed: "Online payment failed",
};

const STATUS_TONES = { pending: "amber", sent: "green", failed: "red", skipped: "neutral" } as const;

function relatedHref(note: AppNotification): string | null {
  if (!note.related_id) return null;
  if (note.related_type === "invoice") return `/dashboard/invoices/${note.related_id}`;
  if (note.related_type === "payment") return `/dashboard/payments/${note.related_id}`;
  if (note.member_id) return `/dashboard/members/${note.member_id}`;
  return null;
}

export default function NotificationsPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "notifications:read");
  const [channel, setChannel] = useState<"" | "in_app" | "email">("in_app");
  const [unread, setUnread] = useState(false);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const list = useApiData(canRead ? `notifications:${gymId}:${channel}:${unread}:${offset}` : null, () =>
    api.notifications.list(gymId, { channel: channel || undefined, unread: unread || undefined, limit: PAGE_SIZE, offset }),
  );

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to notifications.</Alert>;

  async function markRead(id: string) {
    setError(null);
    try {
      await api.notifications.markRead(gymId, id);
      list.reload();
    } catch (err) {
      setError(describeError(err));
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Notifications</h1>
        <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
          Automatic reminders about memberships, invoices and online payments, and the emails sent to members.
        </p>
      </div>
      <Card>
        <div className="mb-4 flex flex-wrap items-center gap-3">
          <label className="text-sm">
            <span className="sr-only">Channel</span>
            <select className={selectClass} value={channel}
              onChange={(e) => { setChannel(e.target.value as typeof channel); setOffset(0); }}>
              <option value="in_app">In-app (staff)</option>
              <option value="email">Emails to members</option>
              <option value="">All</option>
            </select>
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" className="h-4 w-4" checked={unread}
              onChange={(e) => { setUnread(e.target.checked); setOffset(0); }} />
            Unread only
          </label>
        </div>
        {(error || list.error) && <Alert tone="error">{error ?? list.error}</Alert>}
        {list.loading && !list.data ? (
          <FullPageSpinner label="Loading notifications…" />
        ) : list.data && list.data.items.length === 0 ? (
          <p className="py-10 text-center text-sm text-zinc-500">No notifications.</p>
        ) : (
          <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
            {list.data?.items.map((note) => {
              const href = relatedHref(note);
              return (
                <li key={note.id} className={`py-4 ${note.read_at ? "opacity-70" : ""}`}>
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge tone="blue">{KIND_LABELS[note.kind] ?? note.kind}</Badge>
                        {note.channel === "email" && (
                          <Badge tone={STATUS_TONES[note.status]}>Email {note.status}</Badge>
                        )}
                        {!note.read_at && note.channel === "in_app" && <Badge tone="amber">New</Badge>}
                      </div>
                      <p className="font-medium">{note.subject}</p>
                      <p className="text-sm whitespace-pre-line text-zinc-600 dark:text-zinc-400">{note.body}</p>
                      {note.last_error && (
                        <p className="text-xs text-red-700 dark:text-red-400">
                          Last delivery error ({note.attempts} attempt{note.attempts === 1 ? "" : "s"}): {note.last_error}
                        </p>
                      )}
                      <p className="text-xs text-zinc-500">{formatDateTime(note.created_at)}</p>
                    </div>
                    <div className="flex shrink-0 items-center gap-3">
                      {href && <Link href={href} className={linkClass}>Open</Link>}
                      {!note.read_at && note.channel === "in_app" && (
                        <Button variant="secondary" onClick={() => markRead(note.id)}>Mark read</Button>
                      )}
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
        {list.data && (
          <div className="mt-4">
            <Pagination total={list.data.total} limit={PAGE_SIZE} offset={offset} onChange={setOffset} />
          </div>
        )}
      </Card>
    </div>
  );
}
