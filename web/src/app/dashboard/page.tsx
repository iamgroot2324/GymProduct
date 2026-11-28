"use client";

import { ROLE_LABELS, hasPermission, type Permission } from "@gymnexus/api-client";
import Link from "next/link";
import type { ReactNode } from "react";

import { MemberSelfPanel } from "@/components/attendance/MemberAttendance";
import { Alert, Badge, Card, FullPageSpinner, StatCard } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

const PERMISSION_LABELS: Record<string, string> = {
  "gym:read": "View gym profile",
  "gym:update": "Edit gym profile",
  "staff:read": "View team",
  "staff:invite": "Invite staff",
  "staff:manage": "Change roles / remove staff",
  "audit:read": "View audit log",
  "members:read": "View members",
  "members:read_contact": "See member contact details",
  "members:create": "Register members",
  "members:update": "Edit member details",
  "members:manage_status": "Suspend / deactivate members",
  "members:notes": "Read and write private notes",
  "plans:read": "View membership plans",
  "plans:manage": "Create and edit plans",
  "subscriptions:read": "View subscriptions",
  "subscriptions:create": "Assign and renew plans",
  "subscriptions:cancel": "Cancel subscriptions",
  "payments:read": "View payments",
  "payments:record": "Record payments",
  "payments:verify": "Approve bank transfers",
  "payments:refund": "Refund payments",
  "invoices:read": "View invoices",
  "invoices:manage": "Adjust and cancel invoices",
  "finance:read": "Financial reports",
  "finance:settings": "Tax, invoice and payment settings",
  "notifications:read": "View notifications",
  "attendance:read": "See who is in the gym and visit history",
  "attendance:check_in": "Scan QR codes and check members in/out",
  "attendance:manage": "Correct or void visits",
  "attendance:reports": "Attendance analytics and export",
  "self:attendance": "Your check-in code and visits",
  "trainers:read": "View trainers",
  "trainers:manage": "Manage trainers",
  "exercises:read": "View the exercise library",
  "exercises:manage": "Manage exercises",
  "workouts:read": "View workout plans and progress",
  "workouts:manage": "Build and assign workout plans",
  "sessions:read": "View training sessions",
  "sessions:manage": "Book and manage training sessions",
  "sessions:override": "Book outside trainer availability",
  "self:workouts": "Your workouts and training sessions",
};

export default function DashboardOverviewPage() {
  const { me, activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? null;
  const gym = useApiData(gymId ? `gym:${gymId}` : null, () => api.gyms.get(gymId ?? ""));
  const canSeeStaff = hasPermission(activeMembership, "staff:read");
  const staff = useApiData(canSeeStaff && gymId ? `staff-count:${gymId}` : null, () =>
    api.staff.list(gymId ?? "", { limit: 1 }),
  );
  const canInvite = hasPermission(activeMembership, "staff:invite");
  const canSeeMembers = hasPermission(activeMembership, "members:read");
  const memberStats = useApiData(canSeeMembers && gymId ? `member-stats:${gymId}` : null, () =>
    api.members.stats(gymId ?? ""),
  );
  const invites = useApiData(canInvite && gymId ? `invite-count:${gymId}` : null, () =>
    api.invitations.list(gymId ?? "", { status: "pending", limit: 1 }),
  );

  if (!activeMembership || !me) return null;
  if (gym.loading && !gym.data) return <FullPageSpinner label="Loading gym…" />;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Welcome, {me.user.full_name.split(" ")[0]}</h1>
        <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
          You&apos;re working in <strong>{activeMembership.gym.name}</strong> as{" "}
          {ROLE_LABELS[activeMembership.role].toLowerCase()}.
        </p>
      </div>
      {gym.error && <Alert tone="error">{gym.error}</Alert>}
      {activeMembership.member_id && gymId && <MemberSelfPanel gymId={gymId} />}
      <TrainingLinks />

      {canSeeMembers && (
        <section aria-label="Member statistics" className="space-y-3">
          {memberStats.error && <Alert tone="error">{memberStats.error}</Alert>}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <StatCard label="Total members" value={memberStats.data?.total} />
            <StatCard label="Active members" value={memberStats.data?.active} tone="green" />
            <StatCard
              label="Inactive / suspended"
              value={memberStats.data ? memberStats.data.inactive + memberStats.data.suspended : undefined}
              tone="amber"
              hint={memberStats.data ? `${memberStats.data.inactive} inactive · ${memberStats.data.suspended} suspended` : undefined}
            />
            <StatCard label="Expired memberships" value={memberStats.data?.expired_memberships} tone="red" />
            <StatCard label="New members this month" value={memberStats.data?.new_this_month} />
            <StatCard
              label="Active subscriptions"
              value={memberStats.data?.active_subscriptions}
              tone="green"
              hint={memberStats.data ? `${memberStats.data.expiring_soon} ending within 7 days` : undefined}
            />
          </div>
          <Link href="/dashboard/members" className="inline-block text-sm font-semibold text-emerald-700 hover:underline dark:text-emerald-400">
            View members →
          </Link>
        </section>
      )}

      <div className="grid gap-6 md:grid-cols-3">
        <Card title="Gym profile" className="md:col-span-2">
          {gym.data && (
            <dl className="grid gap-4 text-sm sm:grid-cols-2">
              <Detail label="Name" value={gym.data.name} />
              <Detail label="Status" value={<Badge tone={gym.data.status === "active" ? "green" : "red"}>{gym.data.status}</Badge>} />
              <Detail label="Time zone" value={gym.data.timezone} />
              <Detail label="Currency" value={gym.data.currency} />
              <Detail label="Phone" value={gym.data.phone ?? "—"} />
              <Detail label="City" value={gym.data.city ?? "—"} />
            </dl>
          )}
        </Card>
        <Card title="Your access">
          <ul className="space-y-2 text-sm">
            {activeMembership.permissions.map((permission) => (
              <li key={permission} className="flex items-center gap-2">
                <span aria-hidden="true" className="text-emerald-600">✓</span>
                {PERMISSION_LABELS[permission] ?? permission}
              </li>
            ))}
          </ul>
        </Card>
      </div>

      {(canSeeStaff || canInvite) && (
        <div className="grid gap-6 sm:grid-cols-2">
          {canSeeStaff && (
            <Card title="Team members">
              <p className="text-3xl font-bold">{staff.data?.total ?? "—"}</p>
              <Link href="/dashboard/staff" className="mt-2 inline-block text-sm font-semibold text-emerald-700 hover:underline dark:text-emerald-400">
                Manage team →
              </Link>
            </Card>
          )}
          {canInvite && (
            <Card title="Pending invitations">
              <p className="text-3xl font-bold">{invites.data?.total ?? "—"}</p>
              <Link href="/dashboard/staff" className="mt-2 inline-block text-sm font-semibold text-emerald-700 hover:underline dark:text-emerald-400">
                Invite staff →
              </Link>
            </Card>
          )}
        </div>
      )}
    </div>
  );
}

function Detail({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div>
      <dt className="text-zinc-500 dark:text-zinc-400">{label}</dt>
      <dd className="mt-0.5 font-medium">{value}</dd>
    </div>
  );
}

const QUICK_LINKS: ReadonlyArray<{ href: string; label: string; hint: string; show: (p: (x: Permission) => boolean, role: string) => boolean }> = [
  { href: "/dashboard/my-workouts", label: "My workouts", hint: "Start or continue today's workout", show: (p, role) => role === "member" && p("self:workouts") },
  { href: "/dashboard/my-sessions", label: "Personal training", hint: "Book and manage sessions", show: (p, role) => role === "member" && p("self:workouts") },
  { href: "/dashboard/trainers/me", label: "My training", hint: "Your members and workload", show: (_p, role) => role === "trainer" },
  { href: "/dashboard/training-sessions", label: "Training schedule", hint: "This week's sessions", show: (p) => p("sessions:read") },
  { href: "/dashboard/workout-assignments", label: "Workout assignments", hint: "Plans given to members", show: (p) => p("workouts:read") },
];

/** Shortcuts to the training features this role can use. */
function TrainingLinks() {
  const { activeMembership } = useAuth();
  if (!activeMembership) return null;
  const can = (permission: Permission) => hasPermission(activeMembership, permission);
  const links = QUICK_LINKS.filter((link) => link.show(can, activeMembership.role));
  if (links.length === 0) return null;
  return (
    <nav aria-label="Training shortcuts" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {links.map((link) => (
        <Link key={link.href} href={link.href}
          className="rounded-xl border border-zinc-200 bg-white p-4 shadow-sm hover:border-emerald-500 focus-visible:outline-2 focus-visible:outline-emerald-600 dark:border-zinc-800 dark:bg-zinc-900">
          <span className="block font-semibold">{link.label}</span>
          <span className="block text-sm text-zinc-600 dark:text-zinc-400">{link.hint}</span>
        </Link>
      ))}
    </nav>
  );
}
