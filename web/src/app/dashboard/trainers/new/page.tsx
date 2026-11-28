"use client";

import { describeError, hasPermission, type Trainer, type TrainerInvite } from "@gymnexus/api-client";
import Link from "next/link";
import { useState } from "react";

import { InviteResult } from "@/components/trainers/InviteResult";
import { TrainerForm } from "@/components/trainers/TrainerForm";
import { Alert, Card } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";

export default function NewTrainerPage() {
  const { activeMembership } = useAuth();
  const [invite, setInvite] = useState(true);
  const [created, setCreated] = useState<{ trainer: Trainer; sent?: TrainerInvite; inviteError?: string } | null>(null);

  if (!activeMembership) return null;
  if (!hasPermission(activeMembership, "trainers:manage")) {
    return <Alert tone="warning">Your role does not allow adding trainers.</Alert>;
  }
  const gymId = activeMembership.gym.id;

  if (created) {
    const { trainer, sent, inviteError } = created;
    return (
      <div className="mx-auto max-w-3xl space-y-6">
        <h1 className="text-2xl font-bold tracking-tight">Trainer created</h1>
        <Card>
          <div className="space-y-4">
            <p className="text-sm">
              <strong>{trainer.full_name}</strong>{" "}
              {trainer.account.state === "linked" ? "was linked to their existing trainer login." : "was added."}
            </p>
            {sent && <InviteResult invite={sent} />}
            {inviteError && <Alert tone="warning">The invitation could not be sent: {inviteError}</Alert>}
            <Link href={`/dashboard/trainers/${trainer.id}`} className="font-medium text-emerald-700 hover:underline dark:text-emerald-400">
              Open trainer profile →
            </Link>
          </div>
        </Card>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">Add trainer</h1>
      <Card description="If this email already has a trainer login in this gym, it is linked automatically.">
        <label className="mb-5 flex items-center gap-2 text-sm">
          <input type="checkbox" checked={invite} onChange={(e) => setInvite(e.target.checked)} />
          Invite the trainer to create a login after saving
        </label>
        <TrainerForm
          submitLabel="Create trainer"
          onSubmit={async (body) => {
            const trainer = await api.trainers.create(gymId, body);
            if (!invite || trainer.account.state !== "not_linked") {
              setCreated({ trainer });
              return;
            }
            try {
              setCreated({ trainer, sent: await api.trainers.invite(gymId, trainer.id) });
            } catch (err) {
              setCreated({ trainer, inviteError: describeError(err) });
            }
          }}
        />
      </Card>
    </div>
  );
}
