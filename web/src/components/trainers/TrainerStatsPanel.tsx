"use client";

import { formatInGymTime, type TrainerDashboard } from "@gymnexus/api-client";

import { Card, StatCard } from "@/components/ui";

/** Workload statistics and the next sessions of one trainer. */
export function TrainerStatsPanel({ dashboard, timezone }: { dashboard: TrainerDashboard; timezone: string }) {
  const { stats, next_sessions: next } = dashboard;
  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Assigned members" value={stats.active_members} tone="green" />
        <StatCard label="Upcoming sessions" value={stats.upcoming_sessions}
          hint={`${stats.sessions_next_7_days} in the next 7 days (${stats.booked_hours_next_7_days} h)`} />
        <StatCard label="Completed (30 days)" value={stats.completed_sessions_30_days}
          hint={`${stats.completed_sessions_total} completed in total`} tone="green" />
        <StatCard label="No-shows / cancelled (30 days)"
          value={`${stats.no_show_sessions_30_days} / ${stats.cancelled_sessions_30_days}`}
          tone={stats.no_show_sessions_30_days > 0 ? "amber" : "neutral"} />
        <StatCard label="Weekly available hours" value={stats.weekly_available_hours} />
        <StatCard label="Active workout assignments" value={stats.active_workout_assignments} />
      </div>
      <Card title="Next sessions">
        {next.length === 0 ? (
          <p className="text-sm text-zinc-500">No upcoming sessions.</p>
        ) : (
          <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
            {next.map((s) => (
              <li key={s.id} className="flex justify-between py-2">
                <span>{s.member_name}</span>
                <span className="text-zinc-600 dark:text-zinc-400">
                  {formatInGymTime(s.starts_at, timezone)} – {formatInGymTime(s.ends_at, timezone, { timeOnly: true })}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
