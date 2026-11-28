"use client";

import {
  WORKOUT_STATUS_LABELS,
  describeError,
  formatInGymTime,
  hasPermission,
  plannedSummary,
  setSummary,
  type WorkoutExercise,
  type WorkoutSession,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import { Alert, Badge, Button, Card, FullPageSpinner, TextAreaField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDate } from "@/lib/format";

const input = "w-20 rounded-md border border-zinc-300 bg-white px-2 py-1 text-sm dark:border-zinc-700 dark:bg-zinc-900";

/** Track a workout in progress, or show a finished workout's summary (read-only). */
export function WorkoutSessionView() {
  const { workoutId } = useParams<{ workoutId: string }>();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const allowed = hasPermission(activeMembership, "self:workouts") && Boolean(activeMembership?.member_id);
  const [session, setSession] = useState<WorkoutSession | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notes, setNotes] = useState("");
  const [confirmAbandon, setConfirmAbandon] = useState(false);

  useEffect(() => {
    if (!gymId || !allowed) return;
    let active = true;
    api.workouts.get(gymId, workoutId).then(
      (s) => active && setSession(s),
      (err: unknown) => active && setLoadError(describeError(err)),
    );
    return () => {
      active = false;
    };
  }, [gymId, workoutId, allowed]);

  if (!activeMembership) return null;
  if (!allowed) return <Alert tone="warning">Workout tracking is available to member accounts.</Alert>;
  if (loadError) return <Alert tone="error">{loadError}</Alert>;
  if (!session) return <FullPageSpinner label="Loading workout…" />;
  const s = session;
  const live = s.status === "in_progress";
  const timezone = activeMembership.gym.timezone;

  async function run(action: () => Promise<WorkoutSession>) {
    setBusy(true);
    setError(null);
    try {
      setSession(await action());
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <Link href="/dashboard/my-workouts" className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">← My workouts</Link>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Day {s.day_number} · {s.day_title}</h1>
          <p className="text-sm text-zinc-500">
            {s.plan_name} (version {s.plan_version}) · {formatDate(s.workout_date)} · started {formatInGymTime(s.started_at, timezone, { timeOnly: true })}
            {s.completed_at ? ` · finished ${formatInGymTime(s.completed_at, timezone, { timeOnly: true })}` : ""}
          </p>
        </div>
        <Badge tone={live ? "blue" : s.status === "completed" ? "green" : "neutral"}>{WORKOUT_STATUS_LABELS[s.status]}</Badge>
      </div>
      {error && <Alert tone="error">{error}</Alert>}
      {s.day_notes && <Alert tone="info">{s.day_notes}</Alert>}

      {!live && (
        <Card title={s.status === "completed" ? "Workout summary" : "Abandoned workout"}>
          <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
            <div><dt className="text-zinc-500">Exercises done</dt><dd className="text-lg font-semibold">{s.totals.exercises_completed}/{s.totals.exercises_total}</dd></div>
            <div><dt className="text-zinc-500">Skipped</dt><dd className="text-lg font-semibold">{s.totals.exercises_skipped}</dd></div>
            <div><dt className="text-zinc-500">Sets recorded</dt><dd className="text-lg font-semibold">{s.totals.sets_recorded}</dd></div>
            <div><dt className="text-zinc-500">Volume</dt><dd className="text-lg font-semibold">{Number(s.totals.total_volume_kg)} kg</dd></div>
          </dl>
          {s.notes && <p className="mt-3 text-sm whitespace-pre-line">Notes: {s.notes}</p>}
          <p className="mt-3 text-xs text-zinc-500">Finished workouts are kept as history and cannot be changed.</p>
        </Card>
      )}

      {s.exercises.map((exercise) => (
        <ExerciseCard key={exercise.id} exercise={exercise} live={live} busy={busy}
          onSave={(n, values) => run(() => api.workouts.recordSet(gymId, s.id, exercise.id, n, values))}
          onComplete={() => run(() => api.workouts.completeExercise(gymId, s.id, exercise.id))}
          onSkip={() => run(() => api.workouts.skipExercise(gymId, s.id, exercise.id))} />
      ))}

      {live && (
        <Card title="Finish">
          <TextAreaField label="Notes (optional, only you and your trainers see them)" name="notes" rows={2} maxLength={2000}
            value={notes} onChange={(e) => setNotes(e.target.value)} />
          <div className="mt-3 flex flex-wrap gap-2">
            <Button loading={busy} onClick={() => void run(() => api.workouts.complete(gymId, s.id, notes))}>Complete workout</Button>
            {confirmAbandon ? (
              <>
                <Button variant="danger" loading={busy} onClick={() => void run(() => api.workouts.abandon(gymId, s.id))}>Yes, abandon</Button>
                <Button variant="ghost" onClick={() => setConfirmAbandon(false)}>Keep going</Button>
              </>
            ) : (
              <Button variant="ghost" onClick={() => setConfirmAbandon(true)}>Abandon</Button>
            )}
          </div>
        </Card>
      )}
    </div>
  );
}

function ExerciseCard({ exercise, live, busy, onSave, onComplete, onSkip }: {
  exercise: WorkoutExercise;
  live: boolean;
  busy: boolean;
  onSave: (setNumber: number, values: { reps: number | null; weight_kg: string | null; duration_seconds: number | null }) => Promise<void>;
  onComplete: () => Promise<void>;
  onSkip: () => Promise<void>;
}) {
  const recorded = new Map(exercise.sets.map((set) => [set.set_number, set]));
  const [extra, setExtra] = useState(0);
  const rows = Math.max(exercise.planned.sets, ...exercise.sets.map((set) => set.set_number), 0) + extra;
  const editable = live && exercise.status !== "skipped";
  return (
    <Card title={`${exercise.position}. ${exercise.exercise.name}`} description={`Planned: ${plannedSummary(exercise.planned)}`}
      actions={exercise.status ? <Badge tone={exercise.status === "completed" ? "green" : "amber"}>{exercise.status === "completed" ? "Done" : "Skipped"}</Badge> : undefined}>
      {exercise.planned.notes && <p className="mb-2 text-sm text-zinc-600 dark:text-zinc-400">{exercise.planned.notes}</p>}
      <ul className="space-y-2">
        {Array.from({ length: rows }, (_, i) => i + 1).map((n) => (
          <SetRow key={n} n={n} recorded={recorded.get(n)} editable={editable} busy={busy} onSave={(values) => onSave(n, values)} />
        ))}
      </ul>
      {editable && (
        <div className="mt-3 flex flex-wrap gap-2">
          {rows < 50 && <Button variant="ghost" onClick={() => setExtra((x) => x + 1)}>Add set</Button>}
          {exercise.status !== "completed" && <Button variant="secondary" loading={busy} onClick={() => void onComplete()}>Mark done</Button>}
          {!exercise.status && <Button variant="ghost" onClick={() => void onSkip()}>Skip</Button>}
        </div>
      )}
    </Card>
  );
}

function SetRow({ n, recorded, editable, busy, onSave }: {
  n: number;
  recorded?: WorkoutExercise["sets"][number];
  editable: boolean;
  busy: boolean;
  onSave: (values: { reps: number | null; weight_kg: string | null; duration_seconds: number | null }) => Promise<void>;
}) {
  const [reps, setReps] = useState(recorded?.reps?.toString() ?? "");
  const [weight, setWeight] = useState(recorded?.weight_kg ?? "");
  const [duration, setDuration] = useState(recorded?.duration_seconds?.toString() ?? "");
  if (!editable) {
    return <li className="text-sm">Set {n}: {recorded ? setSummary(recorded) : <span className="text-zinc-400">not recorded</span>}</li>;
  }
  return (
    <li className="flex flex-wrap items-end gap-2 text-xs">
      <span className="w-12 pb-1.5 text-sm font-medium">Set {n}</span>
      <label>Reps<input aria-label={`Set ${n} reps`} type="number" min={0} max={1000} className={input + " block"} value={reps} onChange={(e) => setReps(e.target.value)} /></label>
      <label>Weight (kg)<input aria-label={`Set ${n} weight`} type="number" min={0} max={1000} step="0.5" className={input + " block"} value={weight} onChange={(e) => setWeight(e.target.value)} /></label>
      <label>Seconds<input aria-label={`Set ${n} seconds`} type="number" min={0} max={14400} className={input + " block"} value={duration} onChange={(e) => setDuration(e.target.value)} /></label>
      <Button variant="secondary" loading={busy} disabled={!reps && !weight && !duration}
        onClick={() => void onSave({
          reps: reps === "" ? null : Number(reps),
          weight_kg: weight === "" ? null : weight,
          duration_seconds: duration === "" ? null : Number(duration),
        })}>
        {recorded ? "Update" : "Save"}
      </Button>
      {recorded && <span className="pb-1.5 text-emerald-700 dark:text-emerald-400">✓ {setSummary(recorded)}</span>}
    </li>
  );
}
