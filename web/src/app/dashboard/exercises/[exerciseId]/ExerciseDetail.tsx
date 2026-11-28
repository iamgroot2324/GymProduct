"use client";

import {
  DIFFICULTY_LABELS,
  EXERCISE_CATEGORY_LABELS,
  EXERCISE_TYPE_LABELS,
  describeError,
  exerciseRecommendation,
  hasPermission,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { DIFFICULTY_TONES } from "@/components/exercises/ExerciseForm";
import { Alert, Badge, Button, Card, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

export function ExerciseDetail() {
  const { exerciseId } = useParams<{ exerciseId: string }>();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "exercises:read");
  const exercise = useApiData(gymId && canRead ? `exercise:${exerciseId}` : null, () => api.exercises.get(gymId, exerciseId));
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to the exercise library.</Alert>;
  if (exercise.loading && !exercise.data) return <FullPageSpinner label="Loading exercise…" />;
  if (exercise.error || !exercise.data) return <Alert tone="error">{exercise.error ?? "Exercise not found."}</Alert>;
  const e = exercise.data;

  async function toggleArchive() {
    setBusy(true);
    setError(null);
    try {
      if (e.is_active) await api.exercises.archive(gymId, e.id);
      else await api.exercises.restore(gymId, e.id);
      setNotice(e.is_active ? "Exercise archived." : "Exercise restored.");
      setConfirming(false);
      exercise.reload();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <Link href="/dashboard/exercises" className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">← Exercise library</Link>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">{e.name}</h1>
          <div className="mt-2 flex flex-wrap gap-2">
            <Badge tone="neutral">{EXERCISE_CATEGORY_LABELS[e.category]}</Badge>
            <Badge tone="neutral">{EXERCISE_TYPE_LABELS[e.exercise_type]}</Badge>
            <Badge tone={DIFFICULTY_TONES[e.difficulty]}>{DIFFICULTY_LABELS[e.difficulty]}</Badge>
            <Badge tone={e.source === "system" ? "neutral" : "blue"}>{e.source === "system" ? "Shared library" : "Our gym"}</Badge>
            {!e.is_active && <Badge tone="amber">Archived</Badge>}
          </div>
        </div>
        {e.editable && (
          <div className="flex gap-2">
            <Link href={`/dashboard/exercises/${e.id}/edit`}
              className="rounded-md border border-zinc-300 px-4 py-2 text-sm font-medium hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800">
              Edit
            </Link>
            <Button variant={e.is_active ? "danger" : "secondary"} onClick={() => setConfirming(true)}>
              {e.is_active ? "Archive" : "Restore"}
            </Button>
          </div>
        )}
      </div>

      {notice && <Alert tone="success">{notice}</Alert>}
      {error && <Alert tone="error">{error}</Alert>}
      {confirming && (
        <div role="alertdialog" aria-labelledby="archive-title" className="rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm dark:border-amber-700 dark:bg-amber-950">
          <p id="archive-title" className="font-medium">{e.is_active ? `Archive ${e.name}?` : `Restore ${e.name}?`}</p>
          <p className="mt-1 text-zinc-700 dark:text-zinc-300">
            {e.is_active
              ? "It will be hidden from the library and can no longer be added to new plans. Existing workout plans keep it."
              : "It will appear in the library again."}
          </p>
          <div className="mt-3 flex gap-2">
            <Button loading={busy} variant={e.is_active ? "danger" : "primary"} onClick={toggleArchive}>
              {e.is_active ? "Archive exercise" : "Restore exercise"}
            </Button>
            <Button variant="ghost" onClick={() => setConfirming(false)}>Cancel</Button>
          </div>
        </div>
      )}
      {e.source === "system" && (
        <Alert tone="info">This is a shared GymNexus exercise. It cannot be edited; add your own variation instead.</Alert>
      )}

      <Card title="Overview">
        {e.description && <p className="mb-4 text-sm">{e.description}</p>}
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
          <dt className="text-zinc-500">Recommended</dt><dd>{exerciseRecommendation(e)}</dd>
          <dt className="text-zinc-500">Target muscles</dt><dd>{e.target_muscles.join(", ") || "—"}</dd>
          <dt className="text-zinc-500">Equipment</dt><dd>{e.equipment.join(", ") || "None"}</dd>
          <dt className="text-zinc-500">Media</dt>
          <dd>
            {e.media_url ? (
              <a href={e.media_url} target="_blank" rel="noopener noreferrer nofollow" className="text-emerald-700 hover:underline dark:text-emerald-400">
                Open image or video ↗
              </a>
            ) : "—"}
          </dd>
        </dl>
      </Card>

      <Card title="Instructions">
        {e.instructions.length === 0 ? (
          <p className="text-sm text-zinc-500">No instructions yet.</p>
        ) : (
          <ol className="list-decimal space-y-1 pl-5 text-sm">
            {e.instructions.map((step, i) => <li key={i}>{step}</li>)}
          </ol>
        )}
      </Card>
    </div>
  );
}
