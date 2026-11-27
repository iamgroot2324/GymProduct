"use client";

import { ROLE_LABELS, hasPermission } from "@gymnexus/api-client";
import Link from "next/link";
import type { ReactNode } from "react";

import { Alert, Badge, Card, FullPageSpinner } from "@/components/ui";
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
