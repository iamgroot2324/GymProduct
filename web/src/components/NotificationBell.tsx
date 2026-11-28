"use client";

import {
  describeError,
  formatInGymTime,
  notificationWebLink,
  type InboxNotification,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { Button, cx } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";

const POLL_MS = 60_000;
/** Dispatched on `window` after notifications are marked read elsewhere (refreshes the count). */
export const INBOX_CHANGED = "gymnexus:inbox-changed";

/** Header bell: unread count (polled) and the latest personal notifications. */
export function NotificationBell() {
  const { activeMembership } = useAuth();
  const router = useRouter();
  const gymId = activeMembership?.gym.id ?? "";
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const isMember = activeMembership?.role === "member";
  const [count, setCount] = useState(0);
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<InboxNotification[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const panel = useRef<HTMLDivElement>(null);

  const refreshCount = useCallback(() => {
    if (!gymId) return;
    api.inbox.unreadCount(gymId).then((r) => setCount(r.unread), () => undefined);
  }, [gymId]);

  useEffect(() => {
    refreshCount();
    const timer = setInterval(refreshCount, POLL_MS);
    window.addEventListener(INBOX_CHANGED, refreshCount);
    return () => {
      clearInterval(timer);
      window.removeEventListener(INBOX_CHANGED, refreshCount);
    };
  }, [refreshCount]);

  useEffect(() => {
    if (!open || !gymId) return;
    let active = true;
    api.inbox.list(gymId, { limit: 8 }).then(
      (page) => active && setItems(page.items),
      (err: unknown) => active && setError(describeError(err)),
    );
    const close = (event: MouseEvent) => {
      if (panel.current && !panel.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => {
      active = false;
      document.removeEventListener("mousedown", close);
    };
  }, [open, gymId]);

  async function openItem(n: InboxNotification) {
    if (!n.read_at) {
      await api.inbox.markRead(gymId, n.id).catch(() => undefined);
      refreshCount();
    }
    setOpen(false);
    const link = notificationWebLink(n, isMember);
    router.push(link ?? "/dashboard/inbox");
  }

  if (!activeMembership) return null;
  return (
    <div className="relative" ref={panel}>
      <button type="button" onClick={() => { setOpen((v) => !v); setItems(null); setError(null); }}
        aria-label={count ? `Notifications, ${count} unread` : "Notifications"} aria-expanded={open}
        className="relative rounded-md p-2 hover:bg-zinc-100 dark:hover:bg-zinc-800">
        <svg aria-hidden="true" viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0" />
        </svg>
        {count > 0 && (
          <span className="absolute -top-0.5 -right-0.5 min-w-5 rounded-full bg-red-600 px-1 text-center text-xs font-semibold text-white">
            {count > 99 ? "99+" : count}
          </span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 z-20 mt-2 w-80 rounded-lg border border-zinc-200 bg-white shadow-lg dark:border-zinc-700 dark:bg-zinc-900">
          <div className="flex items-center justify-between border-b border-zinc-200 px-3 py-2 dark:border-zinc-700">
            <span className="text-sm font-semibold">Notifications</span>
            {count > 0 && (
              <Button variant="ghost" onClick={() => void api.inbox.markAllRead(gymId).then(() => { setCount(0); setItems((list) => list?.map((n) => ({ ...n, read_at: n.read_at ?? new Date().toISOString() })) ?? null); })}>
                Mark all read
              </Button>
            )}
          </div>
          {error && <p className="px-3 py-2 text-sm text-red-600">{error}</p>}
          {items === null && !error && <p className="px-3 py-4 text-sm text-zinc-500">Loading…</p>}
          {items?.length === 0 && <p className="px-3 py-4 text-sm text-zinc-500">No notifications yet.</p>}
          <ul className="max-h-96 divide-y divide-zinc-100 overflow-y-auto dark:divide-zinc-800">
            {items?.map((n) => (
              <li key={n.id}>
                <button type="button" onClick={() => void openItem(n)}
                  className={cx("w-full px-3 py-2 text-left text-sm hover:bg-zinc-50 dark:hover:bg-zinc-800", !n.read_at && "bg-emerald-50 dark:bg-emerald-950/40")}>
                  <span className={cx("block", !n.read_at && "font-semibold")}>{n.subject}</span>
                  <span className="block text-xs text-zinc-500">{formatInGymTime(n.created_at, tz)}</span>
                </button>
              </li>
            ))}
          </ul>
          <Link href="/dashboard/inbox" onClick={() => setOpen(false)}
            className="block border-t border-zinc-200 px-3 py-2 text-center text-sm text-emerald-700 hover:underline dark:border-zinc-700 dark:text-emerald-400">
            View all
          </Link>
        </div>
      )}
    </div>
  );
}
