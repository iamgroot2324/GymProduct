"use client";

import {
  ASSIGNMENT_KIND_LABELS,
  ASSIGNMENT_STATUS_LABELS,
  describeError,
  formatInGymTime,
  hasPermission,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { PlanContentView } from "@/components/plans/PlanContentView";
import { Alert, Badge, Button, Card, FullPageSpinner, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

const TONES = { active: "green", paused: "amber", ended: "neutral" } as const;
type Action = "pause" | "resume" | "end";

export function AssignmentDetail() {
  const { assignmentId } = useParams<{ assignmentId: string }>();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const timezone = activeMembership?.gym.timezone ?? "UTC";
  const canRead = hasPermission(activeMembership, "workouts:read");
  const data = useApiData(gymId && canRead ? `assignment:${assignmentId}` : null, () =>
    api.workoutAssignments.get(gymId, assignmentId),
  );
  const [action, setAction] = useState<Action | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to workout assignments.</Alert>;
  if (data.loading && !data.data) return <FullPageSpinner label="Loading assignment…" />;
  if (data.error || !data.data) return <Alert tone="error">{data.error ?? "Assignment not found."}</Alert>;
  const a = data.data;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!action) return;
    setBusy(true);
    setError(null);
    try {
      if (action === "pause") await api.workoutAssignments.pause(gymId, a.id, reason.trim());
      else if (action === "resume") await api.workoutAssignments.resume(gymId, a.id, reason);
      else await api.workoutAssignments.end(gymId, a.id, reason.trim());
      setAction(null);
      setReason("");
      data.reload();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <Link href="/dashboard/workout-assignments" className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">← Assignments</Link>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">{a.member.full_name}</h1>
          <p className="text-sm text-zinc-500">
            {a.plan.version_name} · version {a.plan.version} · {ASSIGNMENT_KIND_LABELS[a.kind]}
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            <Badge tone={TONES[a.status]}>{ASSIGNMENT_STATUS_LABELS[a.status]}</Badge>
            <Badge tone="neutral">{formatDate(a.start_date)} – {formatDate(a.end_date)}</Badge>
            <Badge tone="neutral">Trainer: {a.trainer?.full_name ?? "none"}</Badge>
          </div>
        </div>
        {a.can_manage && a.status !== "ended" && (
          <div className="flex gap-2">
            {a.status === "active" && <Button variant="secondary" onClick={() => { setAction("pause"); setReason(""); }}>Pause</Button>}
            {a.status === "paused" && <Button variant="secondary" onClick={() => { setAction("resume"); setReason(""); }}>Resume</Button>}
            <Button variant="danger" onClick={() => { setAction("end"); setReason(""); }}>End</Button>
          </div>
        )}
      </div>

      {error && <Alert tone="error">{error}</Alert>}
      {a.status_reason && <Alert tone={a.status === "ended" ? "info" : "warning"}>{ASSIGNMENT_STATUS_LABELS[a.status]}: {a.status_reason}</Alert>}
      {a.plan.newer_version_available && (
        <Alert tone="info">
          Version {a.plan.latest_version} of this plan has been published. This assignment stays on version {a.plan.version};
          end it and assign again to move the member to the new version.
        </Alert>
      )}
      {action && (
        <form onSubmit={submit} className="space-y-3 rounded-lg border border-zinc-200 p-4 dark:border-zinc-700">
          <p className="text-sm font-medium">
            {action === "pause" ? "Pause this assignment" : action === "resume" ? "Resume this assignment" : "End this assignment"}
          </p>
          <TextField label={action === "resume" ? "Note (optional)" : "Reason (required)"} name="reason" value={reason}
            required={action !== "resume"} minLength={3} maxLength={300} onChange={(e) => setReason(e.target.value)} />
          <div className="flex gap-2">
            <Button type="submit" loading={busy} variant={action === "end" ? "danger" : "primary"}
              disabled={action !== "resume" && reason.trim().length < 3}>Confirm</Button>
            <Button variant="ghost" onClick={() => setAction(null)}>Cancel</Button>
          </div>
        </form>
      )}
      {a.instructions && <Card title="Member-specific instructions"><p className="text-sm whitespace-pre-line">{a.instructions}</p></Card>}

      <div>
        <h2 className="mb-3 text-lg font-semibold">Assigned plan (version {a.plan.version}, exactly as published)</h2>
        <PlanContentView content={a.plan_version.content} />
      </div>

      <Card title="History">
        <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
          {a.history.map((e) => (
            <li key={e.id} className="py-2">
              <span className="font-medium capitalize">{e.action}</span>
              {e.reason && <span className="text-zinc-600 dark:text-zinc-400"> · {e.reason}</span>}
              <span className="block text-xs text-zinc-500">
                {formatInGymTime(e.occurred_at, timezone)}{e.actor_name ? ` by ${e.actor_name}` : ""}
              </span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
