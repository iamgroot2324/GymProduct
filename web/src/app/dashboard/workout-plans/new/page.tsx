"use client";

import { describeError, hasPermission, type PlanDetailsInput } from "@gymnexus/api-client";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { PlanDetailsFields } from "@/components/plans/PlanDetailsFields";
import { Alert, Button, Card } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";

export default function NewPlanPage() {
  const { activeMembership } = useAuth();
  const router = useRouter();
  const [details, setDetails] = useState<PlanDetailsInput>({
    name: "",
    goal: "general_fitness",
    difficulty: "beginner",
    duration_weeks: 8,
    days_per_week: 3,
    description: null,
    trainer_notes: null,
  });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (!activeMembership) return null;
  if (!hasPermission(activeMembership, "workouts:manage")) {
    return <Alert tone="warning">Your role does not allow creating workout plans.</Alert>;
  }
  const gymId = activeMembership.gym.id;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const days = Array.from({ length: details.days_per_week }, (_, i) => ({ title: `Workout ${String.fromCharCode(65 + i)}` }));
      const plan = await api.workoutPlans.create(gymId, { ...details, days });
      router.push(`/dashboard/workout-plans/${plan.id}/builder`);
    } catch (err) {
      setError(describeError(err));
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">New workout plan</h1>
      <Card description="The plan starts as a draft. Add exercises in the builder, then publish it.">
        <form onSubmit={submit} className="space-y-5" noValidate>
          {error && <Alert tone="error">{error}</Alert>}
          <PlanDetailsFields value={details} onChange={setDetails} />
          <div className="flex justify-end">
            <Button type="submit" loading={busy}>Create and open builder</Button>
          </div>
        </form>
      </Card>
    </div>
  );
}
