"use client";

import { hasPermission } from "@gymnexus/api-client";
import Link from "next/link";

import { Alert, Card, FullPageSpinner, StatCard } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

/** Completed workouts over time, weekly consistency and personal records per exercise. */
export default function ProgressPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const allowed = hasPermission(activeMembership, "self:workouts") && Boolean(activeMembership?.member_id);
  const progress = useApiData(allowed ? `my-progress:${gymId}` : null, () => api.workouts.progress(gymId));

  if (!activeMembership) return null;
  if (!allowed) return <Alert tone="warning">Progress tracking is available to member accounts.</Alert>;
  if (progress.loading && !progress.data) return <FullPageSpinner label="Loading progress…" />;
  if (progress.error || !progress.data) return <Alert tone="error">{progress.error ?? "No data."}</Alert>;
  const p = progress.data;
  const max = Math.max(1, p.weekly_target ?? 0, ...p.weekly.map((w) => w.completed));

  return (
    <div className="space-y-6">
      <Link href="/dashboard/my-workouts" className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">← My workouts</Link>
      <h1 className="text-2xl font-bold tracking-tight">My progress</h1>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="This week" value={p.weekly_target ? `${p.current_week_completed} / ${p.weekly_target}` : p.current_week_completed}
          hint={p.weekly_target ? "completed / planned training days" : undefined} tone="green" />
        <StatCard label="Last 7 days" value={p.completed_last_7_days} />
        <StatCard label="Last 30 days" value={p.completed_last_30_days}
          hint={p.abandoned_last_30_days ? `${p.abandoned_last_30_days} abandoned` : undefined} />
        <StatCard label="All time" value={p.completed_total} />
      </div>

      <Card title="Completed workouts per week" description="Last 8 weeks">
        <div className="flex h-40 items-end gap-2" role="img" aria-label="Completed workouts per week">
          {p.weekly.map((w) => (
            <div key={w.week_start} className="flex flex-1 flex-col items-center gap-1">
              <span className="text-xs tabular-nums">{w.completed}</span>
              <div className="w-full rounded-t bg-emerald-500" style={{ height: `${(w.completed / max) * 100}%`, minHeight: w.completed ? 4 : 0 }} />
              <span className="text-[10px] text-zinc-500">{formatDate(w.week_start).replace(/,? \d{4}$/, "")}</span>
            </div>
          ))}
        </div>
      </Card>

      <Card title="Personal records" description="Per exercise from completed workouts. Different exercises are never compared.">
        {p.personal_records.length === 0 ? (
          <p className="text-sm text-zinc-500">Complete a workout to see your records.</p>
        ) : (
          <div className="-mx-6 overflow-x-auto">
            <table className="min-w-full text-sm">
              <thead>
                <tr className="text-left text-xs font-semibold tracking-wide text-zinc-500 uppercase">
                  <th scope="col" className="px-6 py-2">Exercise</th>
                  <th scope="col" className="px-6 py-2">Heaviest</th>
                  <th scope="col" className="px-6 py-2">Most reps</th>
                  <th scope="col" className="px-6 py-2">Longest</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                {p.personal_records.map((r) => (
                  <tr key={r.exercise.id}>
                    <td className="px-6 py-2 font-medium">{r.exercise.name}</td>
                    <td className="px-6 py-2">{r.heaviest_kg ? `${Number(r.heaviest_kg)} kg × ${r.heaviest_reps} (${formatDate(r.heaviest_on)})` : "—"}</td>
                    <td className="px-6 py-2">{r.most_reps ? `${r.most_reps} (${formatDate(r.most_reps_on)})` : "—"}</td>
                    <td className="px-6 py-2">{r.longest_seconds ? `${r.longest_seconds} s (${formatDate(r.longest_on)})` : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
