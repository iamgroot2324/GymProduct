"use client";

import { hasPermission } from "@gymnexus/api-client";
import { useRouter } from "next/navigation";

import { ExerciseForm } from "@/components/exercises/ExerciseForm";
import { Alert, Card } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";

export default function NewExercisePage() {
  const { activeMembership } = useAuth();
  const router = useRouter();
  if (!activeMembership) return null;
  if (!hasPermission(activeMembership, "exercises:manage")) {
    return <Alert tone="warning">Your role does not allow adding exercises.</Alert>;
  }
  const gymId = activeMembership.gym.id;
  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">Add exercise</h1>
      <Card description="Added to your gym's library only. Other gyms cannot see it.">
        <ExerciseForm submitLabel="Create exercise" onSubmit={async (body) => {
          const created = await api.exercises.create(gymId, body);
          router.push(`/dashboard/exercises/${created.id}`);
        }} />
      </Card>
    </div>
  );
}
