"use client";

import {
  WORKOUT_STATUS_LABELS,
  describeError,
  hasPermission,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Alert, Badge, Button, Card, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

const TONES = { in_progress: "blue", completed: "green", abandoned: "neutral" } as const;

/** Member home for training: continue or start a workout, recent history. */
export default function MyWorkoutsPage() {
  const { activeMembership } = useAuth();
  const router = useRouter();
  const gymId = activeMembership?.gym.id ?? "";
  const allowed = hasPermission(activeMembership, "self:workouts") && Boolean(activeMembership?.member_id);
  const current = useApiData(allowed ? `my-current:${gymId}` : null, () => api.workouts.current(gymId));
  const assignments = useApiData(allowed ? `my-assignments:${gymId}` : null, () =>
    api.workoutAssignments.mine(gymId, { limit: 20 }),
  );
  const active = assignments.data?.items.find((a) => a.status === "active");
  const plan = useApiData(active ? `my-assignment:${active.id}` : null, () =>
    api.workoutAssignments.myDetail(gymId, active?.id ?? ""),
  );
  const history = useApiData(allowed ? `my-history:${gymId}` : null, () => api.workouts.history(gymId, { limit: 10 }));
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState<number | null>(null);

  if (!activeMembership) return null;
  if (!allowed) return <Alert tone="warning">Workout tracking is available to member accounts.</Alert>;
  if ((current.loading && current.data === undefined && !current.error) || assignments.loading) {
    return <FullPageSpinner label="Loading your workouts…" />;
  }

  async function start(dayNumber: number) {
    if (!active) return;
    setStarting(dayNumber);
    setError(null);
    try {
      const session = await api.workouts.start(gymId, active.id, dayNumber);
      router.push(`/dashboard/my-workouts/${session.id}`);
    } catch (err) {
      setError(describeError(err));
      setStarting(null);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <h1 className="text-2xl font-bold tracking-tight">My workouts</h1>
        <Link href="/dashboard/my-workouts/progress" className="text-sm font-medium text-emerald-700 hover:underline dark:text-emerald-400">
          View progress →
        </Link>
      </div>
      {error && <Alert tone="error">{error}</Alert>}
      {(current.error || assignments.error) && <Alert tone="error">{current.error ?? assignments.error}</Alert>}

      {current.data && (
        <Alert tone="info">
          <span className="font-medium">Workout in progress:</span> {current.data.day_title} ({current.data.plan_name}).{" "}
          <Link href={`/dashboard/my-workouts/${current.data.id}`} className="underline">Continue</Link>
        </Alert>
      )}

      <Card title={active ? `${active.plan_name} · version ${active.version}` : "Your plan"}
        description={active ? `${formatDate(active.start_date)} – ${formatDate(active.end_date)}${active.trainer_name ? ` · Trainer: ${active.trainer_name}` : ""}` : undefined}>
        {!active ? (
          <p className="text-sm text-zinc-500">You have no active workout plan. Ask your trainer or the gym to assign one.</p>
        ) : plan.loading && !plan.data ? (
          <FullPageSpinner label="Loading plan…" />
        ) : (
          <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
            {plan.data?.plan_version.content.days.map((day) => (
              <li key={day.key} className="flex items-center justify-between gap-3 py-2 text-sm">
                <span>
                  <span className="font-medium">Day {day.day_number} · {day.title}</span>
                  <span className="block text-xs text-zinc-500">{day.is_rest_day ? "Rest / recovery" : `${day.items.length} exercise(s)`}</span>
                </span>
                {!day.is_rest_day && (
                  <Button variant="secondary" disabled={Boolean(current.data)} loading={starting === day.day_number}
                    onClick={() => void start(day.day_number)}>
                    Start
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card title="Recent workouts">
        {history.error && <Alert tone="error">{history.error}</Alert>}
        {history.data && history.data.items.length === 0 && <p className="text-sm text-zinc-500">No workouts yet.</p>}
        <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
          {history.data?.items.map((w) => (
            <li key={w.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <Link href={`/dashboard/my-workouts/${w.id}`} className="font-medium text-emerald-700 hover:underline dark:text-emerald-400">
                {formatDate(w.workout_date)} · {w.day_title}
              </Link>
              <span className="flex items-center gap-2 text-zinc-500">
                {w.totals.exercises_completed}/{w.totals.exercises_total} exercises · {w.totals.sets_recorded} sets
                <Badge tone={TONES[w.status]}>{WORKOUT_STATUS_LABELS[w.status]}</Badge>
              </span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
