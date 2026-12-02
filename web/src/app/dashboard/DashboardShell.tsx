"use client";

import { ROLE_LABELS, hasPermission, type GymRole, type Permission } from "@gymnexus/api-client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";

import { BrandMark } from "@/components/AuthLayout";
import { NotificationBell } from "@/components/NotificationBell";
import { Badge, Button, cx } from "@/components/ui";
import { useAuth } from "@/lib/auth/AuthProvider";

// `memberOnly`: self-service pages for member-app logins (owners/managers hold every
// permission, including self:workouts, but have no member record).
const NAV: ReadonlyArray<{ href: string; label: string; permission: Permission; role?: GymRole; memberOnly?: boolean }> = [
  { href: "/dashboard", label: "Overview", permission: "gym:read" },
  { href: "/dashboard/members", label: "Members", permission: "members:read" },
  { href: "/dashboard/plans", label: "Plans", permission: "plans:read" },
  { href: "/dashboard/attendance", label: "Attendance", permission: "attendance:read" },
  { href: "/dashboard/trainers", label: "Trainers", permission: "trainers:read" },
  { href: "/dashboard/exercises", label: "Exercises", permission: "exercises:read" },
  { href: "/dashboard/workout-plans", label: "Workout plans", permission: "workouts:read" },
  { href: "/dashboard/workout-assignments", label: "Assignments", permission: "workouts:read" },
  { href: "/dashboard/training-sessions", label: "Schedule", permission: "sessions:read" },
  { href: "/dashboard/my-workouts", label: "My workouts", permission: "self:workouts", memberOnly: true },
  { href: "/dashboard/my-sessions", label: "Personal training", permission: "self:workouts", memberOnly: true },
  { href: "/dashboard/trainers/me", label: "My training", permission: "sessions:read", role: "trainer" },
  { href: "/dashboard/ai", label: "AI", permission: "ai:use" },
  { href: "/dashboard/finance", label: "Finance", permission: "finance:read" },
  { href: "/dashboard/invoices", label: "Invoices", permission: "invoices:read" },
  { href: "/dashboard/payments", label: "Payments", permission: "payments:read" },
  { href: "/dashboard/notifications", label: "Gym alerts", permission: "notifications:read" },
  { href: "/dashboard/staff", label: "Staff", permission: "staff:read" },
  { href: "/dashboard/settings", label: "Gym settings", permission: "gym:update" },
  { href: "/dashboard/audit", label: "Audit log", permission: "audit:read" },
];

export function DashboardShell({ children }: { children: ReactNode }) {
  const { me, activeMembership, selectGym, logout } = useAuth();
  const pathname = usePathname();
  const router = useRouter();
  const [signingOut, setSigningOut] = useState(false);

  if (!me || !activeMembership) return null; // guarded by RequireAuth/RequireGym
  const usable = me.memberships.filter((m) => m.status === "active" && m.gym.status === "active");

  async function handleLogout() {
    setSigningOut(true);
    await logout();
    router.replace("/login");
  }

  return (
    <div className="flex flex-1 flex-col">
      <header className="border-b border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-4 px-4 py-3 sm:px-6">
          <BrandMark />
          <div className="ml-auto flex flex-wrap items-center gap-3">
            {usable.length > 1 ? (
              <label className="flex items-center gap-2 text-sm">
                <span className="sr-only">Active gym</span>
                <select
                  value={activeMembership.gym.id}
                  onChange={(event) => selectGym(event.target.value)}
                  className="rounded-md border border-zinc-300 bg-white px-2 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
                >
                  {usable.map((m) => (
                    <option key={m.gym.id} value={m.gym.id}>
                      {m.gym.name}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              <span className="text-sm font-medium">{activeMembership.gym.name}</span>
            )}
            <NotificationBell />
            <Badge tone="green">{ROLE_LABELS[activeMembership.role]}</Badge>
            <span className="hidden text-sm text-zinc-600 sm:inline dark:text-zinc-400">{me.user.full_name}</span>
            <Button variant="secondary" onClick={() => void handleLogout()} loading={signingOut}>
              Sign out
            </Button>
          </div>
        </div>
        <nav aria-label="Dashboard" className="mx-auto flex max-w-6xl gap-1 overflow-x-auto px-4 sm:px-6">
          {NAV.filter((item) => hasPermission(activeMembership, item.permission) && (!item.role || item.role === activeMembership.role) && (!item.memberOnly || Boolean(activeMembership.member_id))).map((item) => {
            const active =
              pathname === item.href || (item.href !== "/dashboard" && pathname.startsWith(`${item.href}/`));
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active ? "page" : undefined}
                className={cx(
                  "border-b-2 px-3 py-2.5 text-sm font-medium whitespace-nowrap",
                  active
                    ? "border-emerald-600 text-emerald-700 dark:text-emerald-400"
                    : "border-transparent text-zinc-600 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100",
                )}
              >
                {item.label}
              </Link>
            );
          })}
        </nav>
      </header>
      {/* Re-mount pages when switching gyms so no data from the previous gym lingers. */}
      <main key={activeMembership.gym.id} className="mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-6">
        {children}
      </main>
    </div>
  );
}
