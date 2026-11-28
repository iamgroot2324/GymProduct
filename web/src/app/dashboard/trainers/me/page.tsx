"use client";

import Link from "next/link";

import { MemberPhoto } from "@/components/members/MemberPhoto";
import { TrainerStatsPanel } from "@/components/trainers/TrainerStatsPanel";
import { Alert, Card, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

/** The signed-in trainer's own dashboard: profile, workload and assigned members. */
export default function MyTrainingPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const dashboard = useApiData(gymId ? `my-trainer:${gymId}` : null, () => api.trainers.mine(gymId));
  const trainerId = dashboard.data?.trainer.id;
  const members = useApiData(trainerId ? `my-trainer-members:${trainerId}` : null, () =>
    api.trainers.members(gymId, trainerId ?? "", { limit: 100 }),
  );

  if (!activeMembership) return null;
  if (dashboard.loading && !dashboard.data) return <FullPageSpinner label="Loading your dashboard…" />;
  if (dashboard.error || !dashboard.data) {
    return (
      <Alert tone="warning">
        {dashboard.error ?? "Your account is not linked to a trainer profile in this gym."}
      </Alert>
    );
  }
  const { trainer } = dashboard.data;
  const timezone = activeMembership.gym.timezone;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-4">
        <MemberPhoto kind="trainer" gymId={gymId} memberId={trainer.id} name={trainer.full_name}
          hasPhoto={trainer.has_photo} version={trainer.updated_at} editable={false} onChanged={() => undefined} />
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Welcome, {trainer.full_name}</h1>
          <p className="text-sm text-zinc-600 dark:text-zinc-400">
            {trainer.specializations.join(", ") || "Trainer"} · joined {formatDate(trainer.joining_date)}
          </p>
        </div>
        <Link href={`/dashboard/trainers/${trainer.id}/availability`}
          className="ml-auto rounded-md border border-zinc-300 px-4 py-2 text-sm font-medium hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800">
          My availability
        </Link>
      </div>

      <TrainerStatsPanel dashboard={dashboard.data} timezone={timezone} />

      <Card title="My members">
        {members.error && (
          <Alert tone="error">{members.error}</Alert>
        )}
        {members.loading && !members.data ? (
          <FullPageSpinner label="Loading members…" />
        ) : members.data && members.data.items.length === 0 ? (
          <p className="text-sm text-zinc-500">No members are assigned to you yet.</p>
        ) : (
          <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
            {members.data?.items.map((link) => (
              <li key={link.id} className="flex justify-between py-2">
                <span>
                  {link.member.full_name} <span className="font-mono text-xs text-zinc-500">{link.member.member_code}</span>
                </span>
                <span className="text-zinc-500">since {formatDate(link.started_at)}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
