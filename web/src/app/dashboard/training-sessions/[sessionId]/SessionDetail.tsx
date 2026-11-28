"use client";

import {
  BOOKING_STATE_LABELS,
  describeError,
  formatInGymTime,
  hasPermission,
  type TrainingSessionDetail,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { BOOKING_TONES, SlotPicker } from "@/components/sessions/SlotPicker";
import { Alert, Badge, Button, Card, FullPageSpinner, TextField } from "@/components/ui";
import { api } from "@/lib/api";
import { toZonedInputValue, zonedInputToIso } from "@/lib/attendance";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

type Mode = "cancel" | "reschedule" | "complete" | "no-show" | null;

export function SessionDetail() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const canRead = hasPermission(activeMembership, "sessions:read");
  const canOverride = hasPermission(activeMembership, "sessions:override");
  const data = useApiData(gymId && canRead ? `session:${sessionId}` : null, () => api.trainingSessions.get(gymId, sessionId));
  const [mode, setMode] = useState<Mode>(null);
  const [text, setText] = useState("");
  const [localStart, setLocalStart] = useState("");
  const [overrideReason, setOverrideReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to training sessions.</Alert>;
  if (data.loading && !data.data) return <FullPageSpinner label="Loading session…" />;
  if (data.error || !data.data) return <Alert tone="error">{data.error ?? "Session not found."}</Alert>;
  const s = data.data;
  const started = new Date(s.starts_at) <= new Date();
  const scheduled = s.status === "scheduled";

  async function run(action: () => Promise<TrainingSessionDetail>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      setMode(null);
      setText("");
      data.reload();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (mode === "cancel") void run(() => api.trainingSessions.cancel(gymId, s.id, text.trim()));
    if (mode === "complete") void run(() => api.trainingSessions.complete(gymId, s.id, text));
    if (mode === "no-show") void run(() => api.trainingSessions.noShow(gymId, s.id, text));
    if (mode === "reschedule") {
      const iso = zonedInputToIso(localStart, tz);
      if (!iso) {
        setError("Choose a new start time.");
        return;
      }
      void run(() => api.trainingSessions.reschedule(gymId, s.id, {
        starts_at: iso, duration_minutes: s.duration_minutes, reason: text.trim() || null,
        override_reason: canOverride && overrideReason.trim() ? overrideReason.trim() : null,
      }));
    }
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <Link href="/dashboard/training-sessions" className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">← Schedule</Link>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">{s.member.full_name} with {s.trainer.full_name}</h1>
          <p className="text-sm text-zinc-500">
            {formatInGymTime(s.starts_at, tz)} – {formatInGymTime(s.ends_at, tz, { timeOnly: true })} ({s.duration_minutes} min, {tz})
          </p>
          <div className="mt-2 flex gap-2">
            <Badge tone={BOOKING_TONES[s.booking_state]}>{BOOKING_STATE_LABELS[s.booking_state]}</Badge>
            {s.outside_availability && <Badge tone="amber">Availability override</Badge>}
          </div>
        </div>
        {s.can_manage && scheduled && (
          <div className="flex flex-wrap gap-2">
            {s.booking_state === "pending_confirmation" && (
              <Button loading={busy} onClick={() => void run(() => api.trainingSessions.confirm(gymId, s.id))}>Confirm</Button>
            )}
            {!started && <Button variant="secondary" onClick={() => { setMode("reschedule"); setText(""); setLocalStart(toZonedInputValue(s.starts_at, tz)); }}>Reschedule</Button>}
            {started && <Button variant="secondary" onClick={() => { setMode("complete"); setText(""); }}>Mark attended</Button>}
            {started && <Button variant="secondary" onClick={() => { setMode("no-show"); setText(""); }}>No-show</Button>}
            <Button variant="danger" onClick={() => { setMode("cancel"); setText(""); }}>Cancel</Button>
          </div>
        )}
      </div>
      {error && <Alert tone="error">{error}</Alert>}
      {s.override_reason && <Alert tone="warning">Booked outside normal availability: {s.override_reason}</Alert>}
      {s.cancel_reason && <Alert tone="info">Cancelled: {s.cancel_reason}</Alert>}
      {s.notes && <Card title="Notes"><p className="text-sm whitespace-pre-line">{s.notes}</p></Card>}

      {mode && (
        <form onSubmit={submit} className="space-y-3 rounded-lg border border-zinc-200 p-4 dark:border-zinc-700">
          {mode === "reschedule" && (
            <>
              <p className="text-sm font-medium">Pick a new time</p>
              <SlotPicker gymId={gymId} trainerId={s.trainer.id} duration={s.duration_minutes} timezone={tz}
                selected={zonedInputToIso(localStart, tz)} onPick={(iso) => setLocalStart(toZonedInputValue(iso, tz))} />
              <TextField label="New start (gym time)" name="new_start" type="datetime-local" step={300} value={localStart}
                onChange={(e) => setLocalStart(e.target.value)} />
              {canOverride && (
                <TextField label="Override reason (only if outside availability)" name="override_reason" maxLength={300}
                  value={overrideReason} onChange={(e) => setOverrideReason(e.target.value)} />
              )}
            </>
          )}
          <TextField
            label={mode === "cancel" ? "Cancellation reason (required)" : mode === "reschedule" ? "Reason (optional)" : "Notes (optional)"}
            name="text" value={text} maxLength={mode === "cancel" || mode === "reschedule" ? 300 : 1000}
            required={mode === "cancel"} onChange={(e) => setText(e.target.value)} />
          <div className="flex gap-2">
            <Button type="submit" loading={busy} variant={mode === "cancel" ? "danger" : "primary"}
              disabled={mode === "cancel" && text.trim().length < 3}>Confirm</Button>
            <Button variant="ghost" onClick={() => setMode(null)}>Back</Button>
          </div>
        </form>
      )}

      <Card title="History">
        <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
          {s.history.map((e) => (
            <li key={e.id} className="py-2">
              <span className="font-medium capitalize">{e.action.replace("_", "-")}</span>
              {e.reason && <span className="text-zinc-600 dark:text-zinc-400"> · {e.reason}</span>}
              {e.action === "rescheduled" && typeof e.details.from_starts_at === "string" && (
                <span className="text-zinc-600 dark:text-zinc-400"> · from {formatInGymTime(e.details.from_starts_at, tz)}</span>
              )}
              <span className="block text-xs text-zinc-500">{formatInGymTime(e.occurred_at, tz)}{e.actor_name ? ` by ${e.actor_name}` : ""}</span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
