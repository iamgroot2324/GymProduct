"use client";

import {
  describeError,
  formatInGymTime,
  notificationWebLink,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useState } from "react";

import { INBOX_CHANGED } from "@/components/NotificationBell";
import { Alert, Button, Card, FullPageSpinner, Pagination, cx } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

const PAGE_SIZE = 20;

/** All of my notifications, with read state and email consent for members. */
export default function InboxPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const isMember = activeMembership?.role === "member";
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const list = useApiData(gymId ? `inbox:${gymId}:${unreadOnly}:${offset}` : null, () =>
    api.inbox.list(gymId, { unread: unreadOnly || undefined, limit: PAGE_SIZE, offset }),
  );
  const consent = useApiData(gymId && isMember ? `consent:${gymId}` : null, () => api.inbox.emailConsent(gymId));

  if (!activeMembership) return null;

  async function run(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      window.dispatchEvent(new Event(INBOX_CHANGED));
      list.reload();
      consent.reload();
    } catch (err) {
      setError(describeError(err));
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <h1 className="text-2xl font-bold tracking-tight">My notifications</h1>
        <div className="flex gap-2">
          <Button variant={unreadOnly ? "primary" : "secondary"} onClick={() => { setUnreadOnly((v) => !v); setOffset(0); }}>
            {unreadOnly ? "Showing unread" : "Show unread only"}
          </Button>
          <Button variant="secondary" onClick={() => void run(() => api.inbox.markAllRead(gymId))}>Mark all read</Button>
        </div>
      </div>
      {error && <Alert tone="error">{error}</Alert>}
      {isMember && consent.data && (
        <Card title="Email reminders" description="In-app notifications are always on. Emails are sent only with your consent.">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={consent.data.email_reminders} disabled={!consent.data.has_email}
              onChange={(e) => void run(() => api.inbox.setEmailConsent(gymId, e.target.checked))} />
            Email me reminders and booking updates
            {!consent.data.has_email && <span className="text-zinc-500">(ask the gym to add your email address)</span>}
          </label>
        </Card>
      )}
      <Card>
        {list.error && <Alert tone="error">{list.error}</Alert>}
        {list.loading && !list.data ? (
          <FullPageSpinner label="Loading notifications…" />
        ) : list.data && list.data.items.length === 0 ? (
          <p className="py-10 text-center text-sm text-zinc-500">{unreadOnly ? "No unread notifications." : "No notifications yet."}</p>
        ) : (
          <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
            {list.data?.items.map((n) => {
              const link = notificationWebLink(n, isMember);
              return (
                <li key={n.id} className={cx("flex flex-wrap items-start justify-between gap-3 py-3", !n.read_at && "font-medium")}>
                  <div className="min-w-0 flex-1">
                    <p className="text-sm">{!n.read_at && <span className="mr-2 inline-block h-2 w-2 rounded-full bg-emerald-600" aria-label="Unread" />}{n.subject}</p>
                    <p className="text-sm font-normal text-zinc-600 dark:text-zinc-400">{n.body}</p>
                    <p className="text-xs font-normal text-zinc-500">{formatInGymTime(n.created_at, tz)}</p>
                  </div>
                  <div className="flex gap-2">
                    {link && <Link href={link} className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">Open</Link>}
                    {!n.read_at && <Button variant="ghost" onClick={() => void run(() => api.inbox.markRead(gymId, n.id))}>Mark read</Button>}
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
