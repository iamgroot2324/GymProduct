"use client";

import { hasPermission } from "@gymnexus/api-client";
import { useParams, useRouter } from "next/navigation";

import { TrainerForm } from "@/components/trainers/TrainerForm";
import { Alert, Card, FullPageSpinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

export function EditTrainer() {
  const { trainerId } = useParams<{ trainerId: string }>();
  const router = useRouter();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canManage = hasPermission(activeMembership, "trainers:manage");
  const trainer = useApiData(gymId && canManage ? `trainer:${trainerId}` : null, () => api.trainers.get(gymId, trainerId));

  if (!activeMembership) return null;
  if (!canManage) return <Alert tone="warning">Your role does not allow editing trainers.</Alert>;
  if (trainer.loading && !trainer.data) return <FullPageSpinner label="Loading trainer…" />;
  if (trainer.error || !trainer.data) return <Alert tone="error">{trainer.error ?? "Trainer not found."}</Alert>;
  const current = trainer.data;

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">Edit {current.full_name}</h1>
      <Card>
        <TrainerForm
          initial={current}
          emailLocked={current.account.state === "linked"}
          submitLabel="Save changes"
          onSubmit={async (body) => {
            const { email, ...rest } = body;
            await api.trainers.update(gymId, current.id, current.account.state === "linked" ? rest : { ...rest, email });
            router.push(`/dashboard/trainers/${current.id}`);
          }}
        />
      </Card>
    </div>
  );
}
