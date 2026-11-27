"use client";

import Link from "next/link";

import { useAuth } from "@/lib/auth/AuthProvider";

const primary =
  "inline-flex items-center rounded-md bg-emerald-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-emerald-700";
const secondary =
  "inline-flex items-center rounded-md border border-zinc-300 bg-white px-5 py-2.5 text-sm font-semibold hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-900 dark:hover:bg-zinc-800";

export function HomeActions() {
  const { status, me } = useAuth();

  if (status === "loading") {
    return <div className="h-10 w-64 animate-pulse rounded-md bg-zinc-200 dark:bg-zinc-800" aria-hidden="true" />;
  }
  if (status === "authenticated" && me) {
    return (
      <div className="flex flex-wrap items-center gap-3">
        <Link href="/dashboard" className={primary}>
          Go to dashboard
        </Link>
        <span className="text-sm text-zinc-600 dark:text-zinc-400">Signed in as {me.user.full_name}</span>
      </div>
    );
  }
  return (
    <div className="flex flex-wrap gap-3">
      <Link href="/register" className={primary}>
        Create your gym account
      </Link>
      <Link href="/login" className={secondary}>
        Sign in
      </Link>
    </div>
  );
}
