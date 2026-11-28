"use client";

import { hasPermission } from "@gymnexus/api-client";
import { useParams, useRouter } from "next/navigation";

import { ExerciseForm } from "@/components/exercises/ExerciseForm";
import { Alert, Card, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

export function EditExercise() {
  const { exerciseId } = useParams<{ exerciseId: string }>();
  const router = useRouter();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canManage = hasPermission(activeMembership, "exercises:manage");
  const exercise = useApiData(gymId && canManage ? `exercise:${exerciseId}` : null, () => api.exercises.get(gymId, exerciseId));

  if (!activeMembership) return null;
  if (!canManage) return <Alert tone="warning">Your role does not allow editing exercises.</Alert>;
  if (exercise.loading && !exercise.data) return <FullPageSpinner label="Loading exercise…" />;
  if (exercise.error || !exercise.data) return <Alert tone="error">{exercise.error ?? "Exercise not found."}</Alert>;
  if (!exercise.data.editable) return <Alert tone="warning">Shared library exercises cannot be edited.</Alert>;
  const current = exercise.data;

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">Edit {current.name}</h1>
      <Card>
        <ExerciseForm initial={current} submitLabel="Save changes" onSubmit={async (body) => {
          await api.exercises.update(gymId, current.id, body);
          router.push(`/dashboard/exercises/${current.id}`);
        }} />
      </Card>
    </div>
  );
}
